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
        self.assertEqual(result["row_count"], 2)
        self.assertTrue(result["truncated"])
        self.assertIn("A, B", format_table(result["columns"], result["rows"]))
        self.assertIn("default_transaction_read_only=on", run.call_args.kwargs["env"]["PGOPTIONS"])
        self.assertEqual(run.call_args.kwargs["env"]["PGHOST"], "postgres.cs.rutgers.edu")


class PipelineTests(unittest.TestCase):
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
