"""Local CLI and shared backend for CS336 Project 3.

The LLM runs through the local Ollama API. SQL runs only on iLab over SSH.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import shlex
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from ilab_script import _mask_literals_and_comments, format_table, validate_select


ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL = "qwen2.5-coder:3b"
DEFAULT_HOST = "ilab.cs.rutgers.edu"
DEFAULT_REMOTE_SCRIPT = "cs336-project3/ilab_script.py"


def extract_sql(model_text: str) -> str:
    """Extract one SELECT from a model response without asking the model again."""
    fenced = re.search(r"```(?:sql|postgresql)?\s*([\s\S]*?)```", model_text, re.I)
    candidate = fenced.group(1) if fenced else model_text
    start = re.search(r"(?im)^\s*(?:SQL\s*:\s*)?(SELECT|WITH)\b", candidate)
    if not start:
        raise ValueError("The model did not return a SELECT query")
    candidate = candidate[start.start() :].strip()
    candidate = re.sub(r"(?i)^SQL\s*:\s*", "", candidate).strip()
    masked = _mask_literals_and_comments(candidate)
    terminator = masked.find(";")
    if terminator >= 0:
        remainder = candidate[terminator + 1 :]
        if re.search(r"(?im)^\s*(SELECT|WITH|INSERT|UPDATE|DELETE|DROP|CREATE|ALTER)\b",
                     remainder):
            raise ValueError("The model returned multiple SQL statements")
        candidate = candidate[:terminator]
    else:
        # A trailing prose paragraph is not SQL. The prompt normally prevents it.
        candidate = re.split(r"\n\s*\n", candidate, maxsplit=1)[0]
    return validate_select(candidate)


class OllamaClient:
    def __init__(self, model: str, base_url: str = "http://127.0.0.1:11434"):
        self.model = model
        self.base_url = base_url.rstrip("/")

    def _post(self, route: str, payload: dict, timeout: int = 180) -> dict:
        request = urllib.request.Request(
            self.base_url + route,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.load(response)
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Cannot reach local Ollama: {exc}") from exc

    def verify_size(self) -> str:
        info = self._post("/api/show", {"model": self.model}, timeout=15)
        size = info.get("details", {}).get("parameter_size", "")
        match = re.search(r"([0-9.]+)\s*([BM])", size, re.I)
        if not match:
            raise RuntimeError(f"Cannot verify the parameter count for {self.model}: {size!r}")
        billions = float(match.group(1)) * (1 if match.group(2).upper() == "B" else 0.001)
        if billions > 4:
            raise RuntimeError(f"{self.model} has {size} parameters; the assignment allows at most 4B")
        return size

    def generate(self, prompt: str, max_tokens: int) -> str:
        result = self._post("/api/generate", {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0, "num_ctx": 8192, "num_predict": max_tokens},
        })
        return result.get("response", "").strip()


class SSHQueryRunner:
    def __init__(self, host: str, username: str, password: str,
                 remote_script: str = DEFAULT_REMOTE_SCRIPT,
                 database: str | None = None, db_host: str | None = None):
        try:
            import paramiko
        except ImportError as exc:
            raise RuntimeError("Install the local dependencies: pip install -r requirements.txt") from exc
        self.client = paramiko.SSHClient()
        self.client.load_system_host_keys()
        self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
        try:
            self.client.connect(hostname=host, username=username, password=password,
                                timeout=12, auth_timeout=20, banner_timeout=15,
                                look_for_keys=False, allow_agent=False)
        except Exception as exc:
            self.client.close()
            raise RuntimeError(f"SSH connection failed: {exc}") from exc
        self.remote_script = remote_script
        self.database = database
        self.db_host = db_host
        self.lock = threading.Lock()

    def query(self, sql: str) -> dict:
        sql = validate_select(sql)
        command = "python3 " + shlex.quote(self.remote_script) + " --json "
        if self.database:
            command += "--database " + shlex.quote(self.database) + " "
        if self.db_host:
            command += "--db-host " + shlex.quote(self.db_host) + " "
        command += shlex.quote(sql)
        with self.lock:
            _stdin, stdout, stderr = self.client.exec_command(command, timeout=35)
            output = stdout.read().decode("utf-8", errors="replace")
            error = stderr.read().decode("utf-8", errors="replace")
            status = stdout.channel.recv_exit_status()
        if status != 0:
            raise RuntimeError(error.strip() or f"iLab query failed with exit code {status}")
        try:
            return json.loads(output)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"iLab returned unexpected output: {output[:300]}") from exc

    def close(self) -> None:
        self.client.close()


def record_llm_chat(stage: str, model: str, prompt: str, response: str) -> None:
    path = ROOT / "transcripts" / "runtime_chat.jsonl"
    path.parent.mkdir(exist_ok=True)
    entry = {"time_utc": datetime.now(timezone.utc).isoformat(),
             "stage": stage, "model": model, "prompt": prompt, "response": response}
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False) + "\n")


class Project3Engine:
    def __init__(self, model: OllamaClient, runner: SSHQueryRunner):
        self.model = model
        self.runner = runner
        self.sql_prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")
        self.answer_template = (ROOT / "answer_prompt.txt").read_text(encoding="utf-8")

    def ask(self, question: str) -> dict:
        question = question.strip()
        if not question or len(question) > 1000:
            raise ValueError("Enter a question of 1 to 1,000 characters")
        base_prompt = self.sql_prompt + "\n\nUSER QUESTION:\n" + question + "\n\nSQL:\n"
        failure = ""
        for attempt in range(2):
            correction = ""
            if "too much data" in failure.lower():
                correction = (
                    "\nThe previous query returned too many rows. For a question about "
                    "which years are available, SELECT DISTINCT as_of_year. "
                    "For a request to see records, select a few application columns, "
                    "ORDER BY application_id, and LIMIT 20. Do not use SELECT *."
                )
            prompt = base_prompt if not failure else (
                base_prompt + "\nYour previous attempt failed: " + failure +
                correction + "\nReturn a corrected single SELECT query only.\nSQL:\n")
            raw_sql = self.model.generate(prompt, max_tokens=450)
            record_llm_chat("sql", self.model.model, prompt, raw_sql)
            try:
                sql = extract_sql(raw_sql)
                result = self.runner.query(sql)
                break
            except (ValueError, RuntimeError) as exc:
                failure = str(exc)[:400]
                if attempt == 1:
                    if "too much data" in failure.lower():
                        raise RuntimeError(
                            "That request would return too many rows. Ask which years "
                            "are available, request a 20-row preview, or ask for a count."
                        ) from exc
                    raise RuntimeError(f"Could not run a valid query: {failure}") from exc
        visible = result["rows"][:30]
        payload = json.dumps({"columns": result["columns"], "rows": visible,
                              "rows_provided": len(visible),
                              "returned_rows": result["row_count"],
                              "total_rows": None if result["truncated"] else result["row_count"],
                              "sampled_for_answer": (result["truncated"] or
                                                     len(visible) < result["row_count"]),
                              "truncated": result["truncated"]}, ensure_ascii=False)
        answer_prompt = (self.answer_template.replace("{{QUESTION}}", question)
                         .replace("{{SQL}}", sql).replace("{{RESULTS}}", payload))
        summary = self.model.generate(answer_prompt, max_tokens=250)
        record_llm_chat("answer", self.model.model, answer_prompt, summary)
        if not re.search(r"[A-Za-z]", summary):
            retry_prompt = (answer_prompt +
                            "\nThe previous reply was only a number. Write one complete "
                            "sentence that names what the number measures.\n")
            summary = self.model.generate(retry_prompt, max_tokens=250)
            record_llm_chat("answer_retry", self.model.model, retry_prompt, summary)
        return {"question": question, "sql": sql, "columns": result["columns"],
                "rows": result["rows"], "row_count": result["row_count"],
                "truncated": result["truncated"], "summary": summary,
                "raw_model_sql": raw_sql, "raw_model_answer": summary}

    def close(self) -> None:
        self.runner.close()


def create_engine(host: str, username: str, password: str, model_name: str,
                  remote_script: str, database: str | None = None,
                  db_host: str | None = None) -> Project3Engine:
    model = OllamaClient(model_name)
    size = model.verify_size()
    print(f"Local model: {model_name} ({size} parameters)")
    runner = SSHQueryRunner(host, username, password, remote_script, database, db_host)
    return Project3Engine(model, runner)


def credentials(args: argparse.Namespace) -> tuple[str, str]:
    username = args.ssh_user or input("iLab NetID: ").strip()
    if not username:
        raise ValueError("iLab NetID is required")
    password = getpass.getpass("iLab password (hidden): ")
    if not password:
        raise ValueError("iLab password is required")
    return username, password


def add_connection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--ssh-host", default=DEFAULT_HOST)
    parser.add_argument("--ssh-user", help="iLab NetID; prompted if omitted")
    parser.add_argument("--remote-script", default=DEFAULT_REMOTE_SCRIPT)
    parser.add_argument("--database", help="iLab PostgreSQL database name, if different from NetID")
    parser.add_argument("--db-host", help="PostgreSQL host, if different from postgres.cs.rutgers.edu")
    parser.add_argument("--model", default=DEFAULT_MODEL)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_connection_arguments(parser)
    args = parser.parse_args()
    try:
        username, password = credentials(args)
        engine = create_engine(args.ssh_host, username, password,
                               args.model, args.remote_script, args.database,
                               args.db_host)
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Startup error: {exc}")
        return 1
    try:
        while True:
            try:
                question = input("\nQuestion (exactly 'exit' to quit): ")
            except EOFError:
                break
            if question == "exit":
                break
            try:
                answer = engine.ask(question)
            except (ValueError, RuntimeError) as exc:
                print(f"Error: {exc}")
                continue
            print("\nSQL:", answer["sql"])
            print(format_table(answer["columns"], answer["rows"]))
            count = answer["row_count"]
            print(f"({count} {'row' if count == 1 else 'rows'}" +
                  (f", showing first {len(answer['rows'])}" if answer["truncated"] else "") + ")")
            print("\nAnswer:", answer["summary"])
    finally:
        engine.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
