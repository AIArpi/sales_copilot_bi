# 🛒 Retail Sales – Copilot BI

**A lightweight, local-first analytics companion that turns business questions into auditable SQL, clear charts, and concise summaries.**

<br/>

![Python](https://img.shields.io/badge/Python-3.10+-blue?style=for-the-badge&logo=python)
![Dependencies](https://img.shields.io/badge/Dependencies-Pinned-brightgreen?style=for-the-badge)
![License](https://img.shields.io/badge/License-MIT-yellow?style=for-the-badge)
![Framework](https://img.shields.io/badge/Streamlit-1.37-ff4b4b?style=for-the-badge&logo=streamlit)
![Database](https://img.shields.io/badge/DuckDB-1.0-913a88?style=for-the-badge&logo=duckdb)

---

> **Project description (read this first)**
>
> Retail sales – Copilot BI is a lightweight, local-first analytics companion. It turns everyday business questions into **auditable DuckDB SQL**, clear charts, and **concise executive summaries**—with **guardrails** (templates, parsing, SELECT-only rules, row caps) that keep answers dependable. The app is deliberately minimal in dependencies and opinionated in safety so teams can run it today, inspect the SQL behind every result, and extend it with new recipes or datasets as they grow.

---

## 📚 Table of Contents

- [Why This Matters](#-why-this-matters)
- [Business Goals](#-business-goals)
- [How It Works](#-how-it-works)
- [Features](#-features)
- [Architecture](#-architecture-at-a-glance)
- [Getting Started](#-getting-started)
  - [Prerequisites](#prerequisites)
  - [Setup Instructions](#setup-instructions)
- [Usage Tips](#-usage-tips)
- [Troubleshooting](#-troubleshooting)
- [Roadmap](#-roadmap)
- [License](#-license)

---

## ✨ Why This Matters

- **Faster decisions**: Type a question; get **query + chart + short explanation** in seconds.
- **Trust by design**: SQL is **schema-aware, normalized, and guarded** (SELECT-only, single statement, row caps).
- **Low complexity**: Runs locally on your CSV with **DuckDB**; the only external dependency is the LLM API. But no data is leaving your organization.
- **Built to extend**: Add new analysis templates (“recipes”), plug in other retail datasets, or switch models without rewiring.

> In short: a pragmatic pattern for **safe, useful, cost-aware AI analytics** that fits how real teams work.

---

## 🎯 Business Goals

- **AI-assisted decision making** for commercial teams: explain trends, compare cohorts, flag outliers, and answer “why?” at the speed of chat.
- **Analyst augmentation**: every answer includes the **actual SQL**—auditable, reusable, and easy to productionize.
- **Time-to-value**: familiar UI, single script, opinionated defaults—no heavyweight MLOps required.
- **Engineering quality**: template routing for common intents, strict output rules, SQL normalization, and multi-series visualization—showcasing practical, production-minded AI skills.

---

## 🔧 How It Works

Natural language questions are reliably transformed into **DuckDB SQL** via:

- A **Template Router** for common asks (monthly totals + MoM, holiday vs non-holiday, top stores, YoY%, correlations, quantiles, weekly trend + 4-week MA). Templates are fast and deterministic.
- Otherwise, a compact **LLM prompt** (with schema & “stat recipes”) generates **one** SQL statement.
- The SQL is **normalized** (sqlglot), checked for **SELECT-only**, and executed in DuckDB with a hard **row cap**.
- Results render as **multi-series line charts / bars / scatter** and a **3-bullet explanation** (no chain-of-thought).

---

## 🎁 Features

- **Chat UX** with prepared question buttons (they **inject** text; you still confirm the run).
- **Deterministic modes** for frequent analysis patterns (no guesswork).
- **Robust parsing & fixes**: synonyms → canonical columns, date helpers, minimal GROUP BY autopatches.
- **Downloadables**: `results.csv` and `query.sql` for handoff to BI/DBT/Excel.
- **Demo asset**: `Copilot BI Test analysis.pdf` (screens + commentary) for your stakeholders.

---

## ⚙️ Architecture (at a glance)

```text
User question
└──▶ Template Router (first-hit, deterministic)
    ├──▶ if matched: SQL recipe
    └──▶ else: LLM prompt with schema + "stat recipes"
          └──▶ google-genai (Gemma 3) → one SQL statement
                └──▶ sqlglot normalization + SELECT-only guardrails + row cap
                      └──▶ DuckDB (local) on your Walmart CSV
                            └──▶ pandas DataFrame → Altair chart + 3-bullet summary

```
## 🛡️ Guardrails Baked In

- Single **SELECT** (or `WITH … SELECT`) only; **no DDL/DML/PRAGMA**; single statement.  
- Row cap (default **5,000**).  
- Column name synonyms (e.g., “weekly sales” → `Weekly_Sales`).  
- Correlation uses `corr()` rather than binned averages.  
- Templates win when intent is recognized; the LLM is used only when it adds value.

---

## 💬 Prepared Questions

These buttons inject text into the input box to demonstrate common use cases. You still need to press **"Ask"**.

1. For 2012, show monthly total sales with year-over-year percent change (YoY%).  
2. Show the top 10 stores by total sales across 2010–2012.  
3. Compare average weekly sales for holiday weeks vs non-holiday weeks across all stores (2010–2012) and show the difference.

You can of course ask anything else in free-form.

---

## 🚀 Getting Started

### Prerequisites

- Python **3.10+**  
- A **Google API Key**

### Setup Instructions

**1) Clone the repository and create a virtual environment**

# Clone the repo (not shown, assuming you have the files)
python -m venv .venv

## Activate the environment

**Windows PowerShell**

powershell .\.venv\Scripts\Activate.ps1

**macOS / Linux**

source .venv/bin/activate

---

2) Install dependencies
pip install -r requirements.txt

---

3) Set your Google API Key

Windows PowerShell (requires terminal restart)

setx GOOGLE_API_KEY "your-api-key-here"


macOS / Linux

export GOOGLE_API_KEY="your-api-key-here"


The default model is gemma-3-27b-it. You can change this in the app sidebar or by setting the GEMMA_MODEL environment variable.

---

4) Place the dataset

Ensure your dataset is located at ./data/walmart.csv.
The expected CSV headers (case-insensitive) are:

Store, Date(dd-mm-yyyy), Weekly_Sales, Holiday_Flag, Temperature, Fuel_Price, CPI, Unemployment

---

5) Run the Streamlit app
streamlit run app.py

Open the local URL printed in your terminal (e.g., http://localhost:8501).

---

💡 Usage Tips

Use natural language. Example: “What’s the correlation between fuel price and weekly sales?”
The router will either hit a correlation recipe or instruct the LLM to use corr().

Time-series comparisons. For weekly trend + 4-week MA, the chart renders multiple series automatically.

Diagnostics. Toggle diagnostics in the sidebar if you want to see normalization notes or raw LLM output.

---

🛠️ Troubleshooting

Authentication Error: Ensure your GOOGLE_API_KEY is set correctly. On Windows, remember to reopen your terminal after using setx.

Empty Results: Confirm ./data/walmart.csv exists, its headers match the expected format, and the Date column is formatted as dd-mm-yyyy.

Missing Chart: Visualization is skipped by design if the SQL query output does not contain numeric or date columns suitable for plotting.

---

🗺️ Roadmap

Model switcher (OpenRouter) with curated small/medium models.

Optional two-model path (SQL generator + explainer) with parallel execution.

Lightweight RAG over a metric dictionary and enterprise schema docs.

Query/result caching and export to dbt SQL or notebook stubs.

---

## License

MIT — see [`LICENSE`](LICENSE).

## Author

**Arpad Bihami** — [LinkedIn](https://www.linkedin.com/in/arpadbihami)

> Hiring‑manager note: this project is a sales & marketing copilot that lets non-technical teams ask plain-English questions and instantly get trusted, decision-ready answers—numbers, charts, and a brief takeaway.
