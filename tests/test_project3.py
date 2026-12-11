import io
import json
import unittest
from unittest.mock import patch

from database_llm import Project3Engine, extract_sql
from ilab_script import format_table, run_query, validate_select


class SQLTests(unittest.TestCase):
    def test_extracts_fenced_select(self):
        text = "Here is the answer:\n```sql\nSELECT count(*) FROM application;\n```"
        self.assertEqual(extract_sql(text), "SELECT count(*) FROM application")

    def test_handles_literal_semicolon(self):
        self.assertEqual(validate_select("SELECT ';' AS punctuation;"),
                         "SELECT ';' AS punctuation")

    def test_rejects_multiple_statements_and_writes(self):
        for sql in ("SELECT 1; DELETE FROM application;", "WITH x AS (DELETE FROM application RETURNING *) SELECT * FROM x",
                    "SELECT 1 INTO new_table", "DROP TABLE application",
                    "SELECT * FROM Preliminary"):
            with self.subTest(sql=sql), self.assertRaises(ValueError):
                validate_select(sql)

    def test_rejects_second_statement_in_model_reply(self):
        with self.assertRaises(ValueError):
            extract_sql("SELECT 1;\nDELETE FROM application;")

    @patch("ilab_script.subprocess.run")
    def test_ilab_csv_result(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = 'name,count\n"A, B",2\nC,3\n'
        result = run_query("SELECT name, count FROM example", max_rows=1)
        self.assertEqual(result["columns"], ["name", "count"])
        self.assertEqual(result["rows"], [["A, B", "2"]])
        self.assertEqual(result["row_count"], 1)
        self.assertTrue(result["truncated"])
        self.assertIn("A, B", format_table(result["columns"], result["rows"]))
        self.assertIn("default_transaction_read_only=on", run.call_args.kwargs["env"]["PGOPTIONS"])
        self.assertEqual(run.call_args.kwargs["env"]["PGHOST"], "postgres.cs.rutgers.edu")
        self.assertEqual(run.call_args.args[0][-1],
                         "SELECT * FROM (\nSELECT name, count FROM example\n) AS ilab_query LIMIT 2")

    @patch("ilab_script.subprocess.run")
    def test_ilab_single_column_null(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "largest_loan\n\n1500\n"
        result = run_query("SELECT loan_amount_000s AS largest_loan FROM application")
        self.assertEqual(result["rows"], [[""], ["1500"]])
        self.assertIn("1500", format_table(result["columns"], result["rows"]))

    @patch("ilab_script.subprocess.run")
    def test_ilab_empty_result_and_trailing_comment(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "application_id\n"
        result = run_query("SELECT application_id FROM application WHERE false -- none")
        self.assertEqual(result["rows"], [])
        self.assertEqual(result["row_count"], 0)
        self.assertFalse(result["truncated"])
        self.assertIn("application_id", format_table(result["columns"], result["rows"]))
        self.assertIn("\n) AS ilab_query LIMIT 201", run.call_args.args[0][-1])

    @patch("ilab_script.subprocess.run")
    def test_ilab_exact_row_cap_is_not_truncated(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = "value\n1\n2\n"
        result = run_query("SELECT value FROM example", max_rows=2)
        self.assertEqual(result["row_count"], 2)
        self.assertFalse(result["truncated"])


class PipelineTests(unittest.TestCase):
    @patch("database_llm.record_llm_chat")
    def test_answer_prompt_marks_first_30_of_40_rows_as_sample(self, record):
        class Model:
            model = "test:3b"

            def __init__(self):
                self.prompts = []

            def generate(self, prompt, max_tokens):
                self.prompts.append(prompt)
                if len(self.prompts) == 1:
                    return "SELECT application_id FROM application LIMIT 40"
                return "The explanation covers the first 30 of 40 returned rows."

        class Runner:
            def query(self, sql):
                return {"columns": ["application_id"],
                        "rows": [[str(number)] for number in range(1, 41)],
                        "row_count": 40, "truncated": False}

        model = Model()
        result = Project3Engine(model, Runner()).ask("Show 40 applications")
        answer_prompt = model.prompts[1]
        payload = json.loads(answer_prompt.split("Database result (JSON):\n", 1)[1]
                             .split("\n\nAnswer:", 1)[0])
        self.assertEqual(payload["rows_provided"], 30)
        self.assertEqual(payload["total_rows"], 40)
        self.assertTrue(payload["sampled_for_answer"])
        self.assertFalse(payload["truncated"])
        self.assertEqual(len(result["rows"]), 40)
        self.assertIn("Describe those rows as a sample", answer_prompt)
        self.assertEqual(record.call_count, 2)

    @patch("database_llm.record_llm_chat")
    def test_truncated_result_does_not_claim_exact_total(self, record):
        class Model:
            model = "test:3b"
            prompts = []

            def generate(self, prompt, max_tokens):
                self.prompts.append(prompt)
                return "SELECT application_id FROM application" if len(self.prompts) == 1 else "Here are some applications."

        class Runner:
            def query(self, sql):
                return {"columns": ["application_id"], "rows": [["1"], ["2"]],
                        "row_count": 2, "truncated": True}

        model = Model()
        Project3Engine(model, Runner()).ask("Show applications")
        payload = json.loads(model.prompts[1].split("Database result (JSON):\n", 1)[1]
                             .split("\n\nAnswer:", 1)[0])
        self.assertIsNone(payload["total_rows"])
        self.assertEqual(payload["returned_rows"], 2)
        self.assertTrue(payload["sampled_for_answer"])
        self.assertTrue(payload["truncated"])

    @patch("database_llm.record_llm_chat")
    def test_oversized_result_retries_as_year_lookup(self, record):
        class Model:
            model = "test:3b"

            def __init__(self):
                self.prompts = []
                self.replies = iter([
                    "SELECT * FROM application",
                    "SELECT DISTINCT as_of_year FROM application ORDER BY as_of_year",
                    "The available data is for 2017.",
                ])

            def generate(self, prompt, max_tokens):
                self.prompts.append(prompt)
                return next(self.replies)

        class Runner:
            def query(self, sql):
                if sql == "SELECT * FROM application":
                    raise RuntimeError("Query returned too much data; ask for a count or narrower result")
                return {"columns": ["as_of_year"], "rows": [["2017"]],
                        "row_count": 1, "truncated": False}

        model = Model()
        result = Project3Engine(model, Runner()).ask("Show data for any year?")
        self.assertIn("SELECT DISTINCT as_of_year", model.prompts[1])
        self.assertEqual(result["rows"], [["2017"]])
        self.assertEqual(result["summary"], "The available data is for 2017.")
        self.assertEqual(record.call_count, 3)

    @patch("database_llm.record_llm_chat")
    def test_two_prompt_pipeline(self, record):
        class Model:
            model = "test:3b"
            prompts = []

            def generate(self, prompt, max_tokens):
                self.prompts.append(prompt)
                return "SELECT count(*) AS total FROM application;" if len(self.prompts) == 1 else "349,563 applications."

        class Runner:
            def query(self, sql):
                self.sql = sql
                return {"columns": ["total"], "rows": [["349563"]],
                        "row_count": 1, "truncated": False}

        model, runner = Model(), Runner()
        engine = Project3Engine(model, runner)
        result = engine.ask("How many applications?")
        self.assertIn("CREATE TABLE application", model.prompts[0])
        self.assertIn("349563", model.prompts[1])
        self.assertEqual(runner.sql, "SELECT count(*) AS total FROM application")
        self.assertEqual(result["summary"], "349,563 applications.")
        self.assertEqual(record.call_count, 2)

    @patch("database_llm.record_llm_chat")
    def test_bare_number_answer_is_retried(self, record):
        class Model:
            model = "test:3b"
            replies = iter(["SELECT count(*) FROM application;", "349563", "There are 349,563 applications."])

            def generate(self, prompt, max_tokens):
                return next(self.replies)

        class Runner:
            def query(self, sql):
                return {"columns": ["count"], "rows": [["349563"]],
                        "row_count": 1, "truncated": False}

        result = Project3Engine(Model(), Runner()).ask("How many applications?")
        self.assertEqual(result["summary"], "There are 349,563 applications.")
        self.assertEqual(record.call_count, 3)


if __name__ == "__main__":
    unittest.main()
