# CS336 Project 3: HMDA natural-language queries

This project asks a local language model (3.1B parameters) for one PostgreSQL
`SELECT` query, runs that query against the group's Project 2 database on iLab,
and uses the same model to explain the returned rows. It includes a command-line
program and the optional extra-credit web interface.

## Team

| Member | NetID | Project 3 contribution |
| --- | --- | --- |
| Abubaker Ahmadi | aa4095 | Built and debugged the main program with Claude (transcript 0.1): `database_llm.py`, `ilab_script.py` and the prompts; set up and checked the normalized database on iLab; ran live CLI and web questions; recorded the demo video; coordinated the repository. |
| Ethan Rubinstein | er1027 | Used ChatGPT (transcript 0.4) to evaluate the project and plan and build the extra-credit web interface around the existing backend, switching from Streamlit to an HTML/CSS/JavaScript frontend. towards the end, ran the project on his own laptop and iLab account, fixed a crash in `ilab_script.py` on NULL one-column results, added a `NULLS LAST` rule to `prompt.txt` and a dollar-conversion example to `answer_prompt.txt`, added a test, and verified the hint questions with the local model.|
| Sohaila S Elkhateeb | sse64 | Used Claude (transcript 0.3) to review `web_app.py` and the interface for the live demo, covering error handling, timeouts and UI polish. |
| Mohammed D Khan | mdk193 | Used Google Gemini (transcript 0.5) to review the whole project end to end against the handout and rubric before submission. |

## What each file does

- `database_llm.py`: local interactive program, local LLM calls, SQL extraction,
  SSH connection, second answer prompt, and runtime chat logging.
- `ilab_script.py`: standalone iLab program. Its first argument is one `SELECT`
  query; it prints a readable table. The `--json` option is for the local app.
- `prompt.txt`: compact final schema, code examples, instructions, and sample SQL.
- `answer_prompt.txt`: second prompt for a result-grounded explanation.
- `web_app.py` and `static/`: extra-credit frontend, sortable/filterable table,
  and a toggleable debugging view.
- `db/`: the group's Project 2 database creation scripts, supplied so the
  database can be recreated. They came from our Project 2 submission.
- `transcripts/`: runtime local-model chats and development chat transcripts.

We used chat assistants (Claude, ChatGPT, and Google Gemini) to explain the
assignment, help debug the Python code and prompts, review the web interface, and
evaluate the project. The project decisions and live database checks are
documented below. Complete transcripts of these chats are in `transcripts/`.

## Prerequisites

- Python 3.10 or newer on both the local computer and iLab.
- Ollama running locally with the **3B** model `qwen2.5-coder:3b`. The app
  checks model parameter count and refuses any model above 4B.
- `psql` available on iLab and either the normalized Project 2 tables or the
  Project 1 `preliminary` table in the `aa4095` PostgreSQL database on
  `postgres.cs.rutgers.edu`.
- SSH access to `ilab.cs.rutgers.edu`. The SSH password is entered through
  `getpass`; it is not printed or saved. The iLab host key must already be in
  your local `known_hosts` file. Connect once with normal `ssh` if needed.

The local model choice is documented at the [Ollama model page](https://ollama.com/library/qwen2.5-coder).

## Setup on Windows

First install Ollama using its [official Windows installer](https://ollama.com/download/windows)
and start the Ollama app. Then run these commands from the `Project 3` folder
in PowerShell:

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
ollama --version
ollama pull qwen2.5-coder:3b
```

Ollama must be running in the background. The model download is roughly 1.9 GB.
The local program uses Ollama's API at `http://127.0.0.1:11434` and does not
send the question to an online model.

## Create the normalized database on iLab if it is missing

First use the course's `postgres` command from the iLab shell. Only after the
prompt changes to `aa4095=>`, check whether Project 1's source table exists:

```sql
SELECT count(*) AS preliminary_rows FROM preliminary;
\dt
```

If that count is **349563**, keep the source table. Upload the Project 2
normalization scripts from a separate PowerShell window on your computer:

```powershell
ssh aa4095@ilab.cs.rutgers.edu "mkdir -p ~/cs336-project3"
scp .\db\02_normalize_names.sql .\db\03_normalize_full.sql .\db\run_normalization.sql aa4095@ilab.cs.rutgers.edu:~/cs336-project3/
```

If `preliminary` is absent, first upload the Project 1 loader and original CSV
to that same iLab directory. The CSV is not included in this repository. In
this workspace its path is one directory above `Project 3`; use the location
of your own original CSV if yours is elsewhere:

```powershell
scp .\db\01_load_preliminary.sql ..\hmda_2017_nj_all-records_labels.csv aa4095@ilab.cs.rutgers.edu:~/cs336-project3/
```

Back in the iLab shell, leave `psql` with `\q` if needed, then start it from the
uploaded scripts' directory and run the normalization:

```bash
cd ~/cs336-project3
postgres
```

If `preliminary` was absent, run this **once** at the `aa4095=>` prompt:

```sql
\i 01_load_preliminary.sql
```

Then, whether the source table was already present or was just loaded, run:

```sql
\i run_normalization.sql
SELECT count(*) AS applications FROM application;
SELECT count(*) AS locations FROM location;
```

Expect **349563 applications** and **2135 locations**. The normalization may
take several minutes. Do not rerun the preliminary loader when the source table
already has all 349563 rows; the loader recreates that table.

Upload the iLab script to the **same account that owns the normalized database**:

```powershell
ssh aa4095@ilab.cs.rutgers.edu "mkdir -p ~/cs336-project3"
scp .\ilab_script.py aa4095@ilab.cs.rutgers.edu:~/cs336-project3/
```

Test it on iLab first:

```bash
python3 ~/cs336-project3/ilab_script.py 'SELECT count(*) AS total FROM application'
```

The iLab script sets `PGHOST` to `postgres.cs.rutgers.edu` when the shell has no
`PGHOST` configured, because a plain `psql` command on iLab otherwise connects
to an unrelated local PostgreSQL server. If your course connection differs,
pass `--db-host HOST`. If the database name differs from the account name, add
`--database DATABASE_NAME`. The same options are available in the local programs.
If PostgreSQL reports an authentication error, use the course-provided iLab
database configuration; do not place a password in a script or command line.

## Run the required command-line program

```powershell
.\.venv\Scripts\python.exe database_llm.py --ssh-user aa4095
```

The SSH password prompt is hidden. Ask questions repeatedly; type the exact
string `exit` to close the program. The program prints the SQL, a formatted
result table, and the local LLM's answer.

## Run the extra-credit web interface

```powershell
.\.venv\Scripts\python.exe web_app.py --ssh-user aa4095
```

Open `http://127.0.0.1:8765`. Enter a question, inspect the answer and table,
click column headings to sort, use the filter box, and open **Query trace**
for the original question, generated SQL, database result, and LLM
answer. Click **Ask another question** to return to the input. The server
listens on this computer only; close it with Ctrl+C.
If port 8765 is unavailable, add `--port 8766` and open that port instead.

## How it works and checks

The local model sees the final 24-table Project 2 schema and a few code values.
The source covers New Jersey in 2017. The prompt asks the model to list the
available years when asked and to limit broad record requests to a 20-row
preview. The database caps other results at 201 rows and returns at most 200,
with an indicator if more rows exist. Very wide results may still need a
narrower query.
The program extracts SQL from a model response without another model call. Both the local
program and iLab script validate that it is a single `SELECT` (or a `WITH` query
that leads to `SELECT`). On iLab, `psql` runs with a read-only transaction
default and a 15-second statement timeout. The summary prompt sees at most the
first 30 rows. A truncated result is labeled as such; its exact total is
unknown unless the SQL computes a count. Generated SQL that fails is retried
once with the error.

Run the included logic tests locally:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Challenges and interesting findings

- **Challenge:** The final database has 24 tables. The prompt uses compact
  `CREATE TABLE` statements and explicit join guidance to fit within a small
  model's useful context.
- **Challenge:** Model output may include prose or Markdown. The local program
  extracts and validates a single query before sending it over SSH.
- **Interesting:** The first prompt creates SQL and the second prompt interprets
  the real database output. The answer does not depend on the model guessing
  a number from its training data.
- **Interesting:** Loan amount and applicant income are both stored in thousands
  of dollars, so the suggested comparison query can compare them directly.

## Design decisions and verification

- The application uses the normalized Project 2 database rather than a new
  dataset. On `aa4095`'s iLab account, we checked 349563 application rows and
  2135 location rows after loading the normalization scripts.
- We ran the CLI and web interface against iLab, inspected the generated SQL,
  and checked answers for denial reasons, loan amount versus income, and
  owner-occupied applicant income.
- A broad question about available years initially generated `SELECT * FROM
  application` and hit the output limit. We revised the SQL prompt so a year
  availability question lists distinct years and a broad request for records
  returns a bounded preview.
- The extra-credit interface was revised after review. `static/index.html`,
  `static/style.css`, and `static/app.js` provide the question form, example
  questions, responsive result layout, sortable/filterable table, and query
  trace. We checked the layout at desktop and phone widths and recorded a live
  database demo.

## Submission and demo

The extra-credit frontend is included. `project3_demo.mp4` records three
distinct successful questions against the live iLab database, plus a fourth
multi-row question, table sorting and filtering, and the debugging toggle.

project3_cli_demo.mp4 shows the required command-line program, database_llm.py, answering the three hint questions and a fourth question against the live iLab database, then closing on exit.


## AI chat transcripts


Complete exports of every AI chat used during development are in `transcripts/`:

- `Project 3 HMDA database work - Claude0.1.pdf` (Abubaker): Claude, explaining
  the assignment and building and debugging the project.
- `Web app demo UI 0.3.pdf` (Sohaila): Claude, preparing `web_app.py` for the demo.
- `Evaluate UI Approach 0.4.pdf` (Ethan): ChatGPT, evaluating the project and
  building the web UI.
- `Project End-to-End Evaluation - 0.5.pdf` (Mohammed): Google Gemini, end-to-end review.
- `runtime_chat.jsonl`: every prompt sent to the local model and its reply,
  logged automatically by `database_llm.py`.

The live iLab SSH/database path was verified on `aa4095` with 349563 application
rows and 2135 location rows. The MP4 was decoded successfully after recording.
