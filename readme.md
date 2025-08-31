\# 🛒 Retail sales – Copilot BI



> \*\*Project description (read this first)\*\*

> Retail sales – Copilot BI is a lightweight, local-first analytics companion. It turns everyday business questions into \*\*auditable DuckDB SQL\*\*, clear charts, and \*\*concise executive summaries\*\*—with \*\*guardrails\*\* (templates, parsing, SELECT-only rules, row caps) that keep answers dependable. The app is deliberately minimal in dependencies and opinionated in safety so teams can run it today, inspect the SQL behind every result, and extend it with new recipes or datasets as they grow.



---



\## Why this matters for your org



\- \*\*Faster decisions\*\*: Type a question; get \*\*query + chart + short explanation\*\* in seconds.

\- \*\*Trust by design\*\*: SQL is \*\*schema-aware, normalized, and guarded\*\* (SELECT-only, single statement, row caps).

\- \*\*Low complexity\*\*: Runs locally on your CSV with \*\*DuckDB\*\*; the only external dependency is the LLM API.

\- \*\*Built to extend\*\*: Add new analysis templates (“recipes”), plug in other retail datasets, or switch models without rewiring.



> In short: a pragmatic pattern for \*\*safe, useful, cost-aware AI analytics\*\* that fits how real teams work.



---



\## Business goals (what this demonstrates)



\- \*\*AI-assisted decision making\*\* for commercial teams: explain trends, compare cohorts, flag outliers, and answer “why?” at the speed of chat.

\- \*\*Analyst augmentation\*\*: every answer includes the \*\*actual SQL\*\*—auditable, reusable, and easy to productionize.

\- \*\*Time-to-value\*\*: familiar UI, single script, opinionated defaults—no heavyweight MLOps required.

\- \*\*Engineering quality\*\*: template routing for common intents, strict output rules, SQL normalization, and multi-series visualization—showcasing practical, production-minded AI skills.



\## Technical goal (how it works in plain English)



Natural language questions are reliably transformed into \*\*DuckDB SQL\*\* via:

\- A \*\*Template Router\*\* for common asks (monthly totals + MoM, holiday vs non-holiday, top stores, YoY%, correlations, quantiles, weekly trend + 4-week MA). Templates are fast and deterministic.

\- Otherwise, a compact \*\*LLM prompt\*\* (with schema \& “stat recipes”) generates \*\*one\*\* SQL statement.  

\- The SQL is \*\*normalized\*\* (sqlglot), checked for \*\*SELECT-only\*\*, and executed in DuckDB with a hard \*\*row cap\*\*.  

\- Results render as \*\*multi-series line charts / bars / scatter\*\* and a \*\*3-bullet explanation\*\* (no chain-of-thought).



---



\## What you get



\- \*\*Chat UX\*\* with prepared question buttons (they \*\*inject\*\* text; you still confirm the run).

\- \*\*Deterministic modes\*\* for frequent analysis patterns (no guesswork).

\- \*\*Robust parsing \& fixes\*\*: synonyms → canonical columns, date helpers, minimal GROUP BY autopatches.

\- \*\*Downloadables\*\*: `results.csv` and `query.sql` for handoff to BI/DBT/Excel.

\- \*\*Demo asset\*\*: `Copilot BI Test analysis.pdf` (screens + commentary) for your stakeholders.



---



\## Demo asset



A test run contains screenshots and a short narrative that a non-technical stakeholder can scan in two minutes.



---



\## Architecture (at a glance)

User question

└──> Template Router (first-hit, deterministic)

└──> if matched: SQL recipe

└──> else: LLM prompt with schema + “stat recipes”

└──> google-genai (Gemma 3) → one SQL statement

└──> sqlglot normalization + SELECT-only guardrails + row cap

└──> DuckDB (local) on your Walmart CSV

└──> pandas DataFrame → Altair chart + 3-bullet summary



\*\*Guardrails baked in\*\*

\- Single \*\*SELECT\*\* (or `WITH … SELECT`) only; \*\*no DDL/DML/PRAGMA\*\*; single statement.

\- Row cap (default \*\*5,000\*\*).

\- Column name \*\*synonyms\*\* (e.g., “weekly sales” → `Weekly\_Sales`).

\- \*\*Correlation\*\* uses `corr()` rather than binned averages.

\- \*\*Templates\*\* win when intent is recognized; LLM used only when it adds value.



---



\## Prepared questions (inject text; you press “Ask”)



1\. \*\*For 2012, show monthly total sales with year-over-year percent change (YoY%).\*\*  

2\. \*\*Show the top 10 stores by total sales across 2010–2012.\*\*  

3\. \*\*Compare average weekly sales for holiday weeks vs non-holiday weeks across all stores (2010–2012) and show the difference.\*\*



> You can of course ask anything else in free-form.



---



\## Repo structure


Retail-sales-Copilot-BI/

├─ app.py # Streamlit app: UI + templates + LLM prompting + SQL hardening + charts

├─ README.md # this file

├─ requirements.txt # pinned minimal deps

├─ data/

│  └─ walmart.csv # your CSV (rename Kaggle’s file here)

└─ sample/

&nbsp;  └─ query.sql # generated on run (download)




\*\*CSV header expectations (case-insensitive)\*\*  

`Store, Date(dd-mm-yyyy), Weekly\_Sales, Holiday\_Flag, Temperature, Fuel\_Price, CPI, Unemployment`



---



\## Setup (quick)



> Works on Windows/macOS/Linux. Python \*\*3.10+\*\* recommended.



\*\*1) Create venv \& install\*\*



```bash

python -m venv .venv

\# Windows PowerShell: .\\.venv\\Scripts\\Activate.ps1

\# macOS/Linux:       source .venv/bin/activate

pip install -r requirements.txt


2) Add your Google API key



\# Windows PowerShell

setx GOOGLE\_API\_KEY "sk-..."   # reopen terminal



\# macOS / Linux

export GOOGLE\_API\_KEY="sk-..."



Default model is gemma-3-27b-it (change in the sidebar or set GEMMA\_MODEL).



3\) Place the dataset



./data/walmart.csv



4\) Run



python -m streamlit run app.py



Open the printed local URL (e.g., http://localhost:8501).



---



Requirements.txt

streamlit==1.37.1

pandas==2.2.2

duckdb==1.0.0

altair==5.3.0

python-dotenv==1.0.1

google-genai==0.3.0

sqlglot==23.0.0



We intentionally avoid moz-sql-parser to sidestep Windows-specific mo\_imports / mo\_parsing errors.



\## Usage tips



\- \*\*Use natural language.\*\* Example: “What’s the correlation between fuel price and weekly sales?”  

&nbsp; The router will either hit a correlation recipe or instruct the LLM to use `corr()`.



\- \*\*Time-series comparisons.\*\* For weekly trend + 4-week MA, the chart renders \*\*multiple series\*\* automatically.



\- \*\*Diagnostics.\*\* Toggle diagnostics in the sidebar if you want to see normalization notes or raw LLM output.



---



\## Troubleshooting



\- \*\*Auth error:\*\* Ensure `GOOGLE\_API\_KEY` is set; on Windows, reopen the terminal after `setx`.

\- \*\*Empty results:\*\* Confirm `./data/walmart.csv` exists, headers are sane, and the Date column parses as `dd-mm-yyyy`.

\- \*\*Chart missing:\*\* If the output lacks numeric or date columns, visualization is skipped by design.

\- \*\*Windows SQL parser errors:\*\* Not applicable here — we don’t use `moz-sql-parser`.



---



\## Roadmap



\- Model switcher (OpenRouter) with curated small/medium models.

\- Optional two-model path (SQL generator + explainer) with parallel execution when hardware allows.

\- Lightweight RAG over a metric dictionary and enterprise schema docs.

\- Query/result caching and export to \*\*dbt SQL\*\* or notebook stubs.



\## License



MIT (or your preferred license). Add a `LICENSE` file before publishing.









