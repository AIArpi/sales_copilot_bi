"""
Retail sales - Copilot BI  (Single-Model, Template/Parser-Hardened)
==============================================================================

Purpose
-------
Practical BI copilot for the Walmart Kaggle dataset using **one hosted LLM (Gemma 3)** and
**DuckDB**. It focuses on reliability and speed by adding:
  • A **Template Router** for common analytics intents (bypasses the LLM)
  • **Synonym & SQL normalization** (sqlglot) + small deterministic fixes
  • SELECT-only guardrails and hard LIMIT wrapping
  • Heuristic visualization, including **multi-series line charts** (e.g., trend vs 4-week MA)

Key choices (kept simple by design)
-----------------------------------
• Single model via **Google GenAI**; *no* `system_instruction` (Gemma 3 limitation).
  We inline rules into the **user message**, and strip any `<think>…</think>` the model might emit.
• No additional infra (no vector DB, no agents, no multi-model orchestration).
• Only free/open-source helpers: **DuckDB**, **sqlglot**, **Altair**, **pandas**.
  (We deliberately **disable moz-sql-parser** to avoid mo_imports/mo_parsing issues you hit.)

How to run
----------
1) pip install -U streamlit pandas duckdb altair python-dotenv google-genai sqlglot
2) Set your key:
   - Windows PowerShell:   setx GOOGLE_API_KEY "sk-..."    # then reopen terminal
   - macOS/Linux (shell):  export GOOGLE_API_KEY="sk-..."
3) Put CSV at:  ./data/walmart.csv
   Columns (case-insensitive): Store, Date(dd-mm-yyyy), Weekly_Sales, Holiday_Flag, Temperature, Fuel_Price, CPI, Unemployment
4) python -m streamlit run app.py

Environment knobs (optional)
----------------------------
• GEMMA_MODEL  (default: gemma-3-27b-it)
• ROW_LIMIT    (default: 5000)

UI tweaks requested
-------------------
• App title & headings use:  “Retail sales - Copilot BI”
• Only **3 predefined questions** (inject text, do NOT auto-run):
   1) For 2012, show monthly total sales with year-over-year percent change (YoY%).
   2) Show the top 10 stores by total sales across 2010–2012.
   3) Compare average weekly sales for holiday weeks vs non-holiday weeks across all stores (2010–2012) and show the difference.
• Change the run button label to **“Ask”**.
• Diagnostics toggles default **OFF**.
• Visualization supports **variable number of columns**:
   - Date + ≥2 numeric → **multi-series line** (e.g., weekly trend + 4-week MA)
   - Exactly 2 numeric (no date) → **scatter**
   - Categorical + numeric → **bar**

Notes on reliability
--------------------
• Template Router handles: monthly+MoM, holiday vs non-holiday avg, store weekly trend + 4w MA,
  top-N stores, monthly totals by year, DOW averages, correlation (overall/by year), YoY%, quantiles.
• We avoid `GROUP BY` on continuous variables for correlation; prefer DuckDB `corr()` or pair scatter.
• We removed moz-sql-parser to eliminate the **mo_imports / mo_parsing "Missing export()"** error.

"""

from __future__ import annotations

# ──────────────────────────────────────────────────────────────────────────────
# Standard libs
# ──────────────────────────────────────────────────────────────────────────────
import json
import os
import re
import textwrap
from difflib import get_close_matches
from typing import Any, Dict, List, Optional, Tuple

# ──────────────────────────────────────────────────────────────────────────────
# Third-party libs (all free/open-source)
# ──────────────────────────────────────────────────────────────────────────────
import duckdb                   # in-memory analytical SQL engine
import pandas as pd             # data loading / typing / prep
import streamlit as st          # simple UI
import altair as alt            # charts

# SQL parser/normalizer (pure Python, no background threads)
#   pip install sqlglot
import sqlglot
from sqlglot import parse_one

# Google GenAI (Gemini/Gemma) — official SDK
#   pip install -U google-genai
from google import genai
from google.genai import types as genai_types

# Optional dotenv (dev convenience)
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass


# =============================================================================
# App config
# =============================================================================

# Global default (can be changed in sidebar)
GLOBAL_DEFAULT_MODEL = "gemma-3-27b-it"

# Page setup: requested naming
st.set_page_config(page_title="Retail sales - Copilot BI", page_icon="🛒", layout="wide")

# Row cap and token caps are defensive to keep the demo snappy
ROW_LIMIT        = int(os.getenv("ROW_LIMIT", "5000"))
DEFAULT_MODEL    = os.getenv("GEMMA_MODEL", GLOBAL_DEFAULT_MODEL)
DEFAULT_MAXTOK   = 1500
DEFAULT_TEMP_SQL = 0.10
DEFAULT_TEMP_EXP = 0.20


# =============================================================================
# Small utilities
# =============================================================================

def strip_private_thoughts(text: str) -> str:
    """
    Remove any <think>…</think> reasoning blocks and common headings like “Reasoning:”.
    We do not want chain-of-thought in the UI.
    """
    if not text:
        return text
    text = re.sub(r"(?is)<think>.*?</think>", "", text).strip()
    text = re.sub(r"(?i)^\s*(reasoning|thoughts|chain[- ]of[- ]thought)\s*:\s*", "", text).strip()
    return text


def json_dumps_safe(obj: Any) -> str:
    """
    JSON dumper that handles pandas/numpy types (Timestamp, int64, float64, bool_).
    This prevents serialization errors in prompts and diagnostics panels.
    """
    def _default(o: Any):
        if isinstance(o, pd.Timestamp):
            return o.isoformat()
        t = type(o).__name__
        if t in {"int8","int16","int32","int64","uint8","uint16","uint32","uint64"}:
            try: return int(o)
            except Exception: pass
        if t in {"float16","float32","float64"}:
            try: return float(o)
            except Exception: pass
        if t in {"bool_"}:
            try: return bool(o)
            except Exception: pass
        try:
            return str(o)
        except Exception:
            return repr(o)
    return json.dumps(obj, ensure_ascii=False, default=_default)


def safe_word_replace(sql: str, old: str, new: str) -> str:
    """Whole-word, case-insensitive identifier replacement. Safer than naive .replace."""
    if not old or old.lower() == new.lower():
        return sql
    pattern = re.compile(rf"\b{re.escape(old)}\b", flags=re.IGNORECASE)
    return pattern.sub(new, sql)


# =============================================================================
# Data: read CSV → DuckDB table + enriched view
# =============================================================================

def read_walmart_csv(path: str = "./data/walmart.csv") -> pd.DataFrame:
    """
    Load CSV; normalize header cases; parse Date (day-first); coerce numerics; drop incomplete essentials.
    Expected (case-insensitive): Store, Date, Weekly_Sales, Holiday_Flag, Temperature, Fuel_Price, CPI, Unemployment.
    """
    if not os.path.exists(path):
        return pd.DataFrame(columns=[
            "Store","Date","Weekly_Sales","Holiday_Flag","Temperature","Fuel_Price","CPI","Unemployment"
        ])
    df = pd.read_csv(path)

    # Header normalization (simple, robust to spaces/underscores)
    rename = {
        "store": "Store",
        "date": "Date",
        "weekly_sales": "Weekly_Sales",
        "weekly sales": "Weekly_Sales",
        "holiday_flag": "Holiday_Flag",
        "holiday flag": "Holiday_Flag",
        "temperature": "Temperature",
        "fuel_price": "Fuel_Price",
        "fuel price": "Fuel_Price",
        "cpi": "CPI",
        "unemployment": "Unemployment",
    }
    df = df.rename(columns={c: rename.get(c.strip().lower(), c) for c in df.columns})

    # Parse dates (day-first as in sample)
    if "Date" in df.columns:
        df["Date"] = pd.to_datetime(df["Date"], dayfirst=True, errors="coerce")

    # Coerce numerics
    for c in ["Store","Weekly_Sales","Holiday_Flag","Temperature","Fuel_Price","CPI","Unemployment"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # Drop rows missing key fields
    df = df.dropna(subset=["Store","Date","Weekly_Sales"]).reset_index(drop=True)
    df["Store"] = df["Store"].astype("int64", errors="ignore")
    return df


def build_duckdb_from_df(df: pd.DataFrame) -> Optional[duckdb.DuckDBPyConnection]:
    """
    Build an in-memory DuckDB instance with:
      • Base table  walmart
      • Enriched view walmart_enriched (adds time features + is_holiday boolean)
    """
    if df.empty:
        return None
    con = duckdb.connect(database=":memory:")
    con.register("walmart_raw", df)
    con.execute(
        """
        CREATE TABLE walmart AS
        SELECT
            CAST(Store AS BIGINT)                                   AS Store,
            CAST(Date AS DATE)                                      AS Date,
            CAST(Weekly_Sales AS DOUBLE)                            AS Weekly_Sales,
            CAST(COALESCE(Holiday_Flag, 0) AS INTEGER)              AS Holiday_Flag,
            CAST(Temperature AS DOUBLE)                             AS Temperature,
            CAST(Fuel_Price AS DOUBLE)                              AS Fuel_Price,
            CAST(CPI AS DOUBLE)                                     AS CPI,
            CAST(Unemployment AS DOUBLE)                            AS Unemployment
        FROM walmart_raw
        """
    )
    con.execute(
        """
        CREATE VIEW walmart_enriched AS
        SELECT
            Store,
            Date,
            Weekly_Sales,
            Holiday_Flag,
            (Holiday_Flag = 1) AS is_holiday,
            Temperature,
            Fuel_Price,
            CPI,
            Unemployment,
            EXTRACT(YEAR    FROM Date)::INTEGER AS year,
            EXTRACT(MONTH   FROM Date)::INTEGER AS month,
            EXTRACT(DAY     FROM Date)::INTEGER AS day,
            EXTRACT(QUARTER FROM Date)::INTEGER AS quarter,
            EXTRACT(DOW     FROM Date)::INTEGER AS day_of_week,  -- DuckDB: 0=Sunday
            EXTRACT(WEEK    FROM Date)::INTEGER AS week,
            DATE_TRUNC('week', Date)          AS week_start
        FROM walmart
        """
    )
    return con


# =============================================================================
# Prompt scaffolding — schema + STAT recipes embedded in USER content (Gemma-safe)
# =============================================================================

def schema_prompt_text() -> str:
    """
    Schema block, synonyms (natural phrases → canonical columns), STRICT rules, and STAT recipes.
    This content is embedded into the *user* message (Gemma 3 models may reject system_instruction).
    """
    return textwrap.dedent(
        """
        You MUST NOT include chain-of-thought, hidden reasoning, or <think> tags. Output final results only.

        Table walmart_enriched (
          Store BIGINT,
          Date DATE,
          Weekly_Sales DOUBLE,
          Holiday_Flag INTEGER,
          is_holiday BOOLEAN,
          Temperature DOUBLE,
          Fuel_Price DOUBLE,
          CPI DOUBLE,
          Unemployment DOUBLE,
          year INTEGER,
          month INTEGER,
          day INTEGER,
          quarter INTEGER,
          day_of_week INTEGER,
          week INTEGER,
          week_start DATE
        )

        Synonyms → Column mapping (use EXACT column names in SQL):
          - "sales", "revenue", "weekly sales" → Weekly_Sales
          - "holiday", "holiday week", "holiday flag" → is_holiday (boolean) or Holiday_Flag (0/1)
          - "store id", "store number" → Store
          - "fuel price" → Fuel_Price
          - "cpi" → CPI
          - "unemployment rate" → Unemployment

        STRICT DuckDB rules:
          - Single **SELECT** (WITH…SELECT allowed). No PRAGMA/DDL/DML. No multiple statements.
          - Use only the columns listed above; add GROUP BY for aggregates.
          - Prefer readable aliases: SUM(Weekly_Sales) AS total_sales, corr(X,Y) AS pearson_r, etc.
          - Keep total rows ≤ 5000.

        STAT RECIPES (use when relevant):
          • Monthly totals with MoM%:
            WITH monthly AS (
              SELECT DATE_TRUNC('month', Date) AS month_start, SUM(Weekly_Sales) AS total_sales
              FROM walmart_enriched
              -- add WHERE year = {YYYY} when requested
              GROUP BY month_start
            )
            SELECT
              month_start,
              total_sales,
              100.0 * (total_sales - LAG(total_sales) OVER (ORDER BY month_start))
                      / NULLIF(LAG(total_sales) OVER (ORDER BY month_start), 0) AS mom_pct
            FROM monthly
            ORDER BY month_start;

          • Correlation between numeric X and Y:
            SELECT corr(Y, X) AS pearson_r, COUNT(*) AS n
            FROM walmart_enriched
            WHERE X IS NOT NULL AND Y IS NOT NULL;

          • Correlation by year:
            SELECT year, corr(Y, X) AS pearson_r, COUNT(*) AS n
            FROM walmart_enriched
            WHERE X IS NOT NULL AND Y IS NOT NULL
            GROUP BY year
            ORDER BY year;

          • YoY% by month (sales totals):
            WITH m AS (
              SELECT DATE_TRUNC('month', Date) AS month_start, year, SUM(Weekly_Sales) AS total_sales
              FROM walmart_enriched
              GROUP BY month_start, year
            )
            SELECT
              a.month_start,
              a.year,
              a.total_sales,
              100.0 * (a.total_sales - b.total_sales) / NULLIF(b.total_sales, 0) AS yoy_pct
            FROM m a
            LEFT JOIN m b
              ON b.year = a.year - 1 AND b.month_start = a.month_start
            -- add WHERE a.year = {YYYY} when requested
            ORDER BY a.month_start, a.year;

          • Quantiles (distribution) for Weekly_Sales:
            SELECT
              quantile_cont(Weekly_Sales, 0.5) AS p50,
              quantile_cont(Weekly_Sales, 0.9) AS p90,
              quantile_cont(Weekly_Sales, 0.95) AS p95,
              COUNT(*) AS n
            FROM walmart_enriched;
        """
    ).strip()


SQL_RULES = """
You are a BI SQL assistant. Convert the user question into ONE DuckDB SQL query over `walmart_enriched`.
Do NOT reveal chain-of-thought or <think> content. Output final SQL only.

STRICT rules:
- Output **ONLY SQL**. No prose. No code fences.
- ONE statement (SELECT or WITH…SELECT). No PRAGMA/DDL/DML.
- Use EXACT column names from the schema.
- Add GROUP BY for aggregates.
- Keep rows ≤ 5000 (ORDER BY/LIMIT for rankings).
- If asked about correlation/relationship/association, prefer `corr()` or return raw pairs; do NOT group by a continuous variable like Fuel_Price.
"""

EXPLAIN_RULES = """
You are a retail analytics explainer. Do NOT reveal chain-of-thought or <think>.
Write **3 concise bullets** for business readers based ONLY on the ANALYSIS JSON. ≤60 words total.
"""


# =============================================================================
# Google GenAI (Gemma) — inline rules (no system_instruction)
# =============================================================================

def build_genai_client(api_key: str) -> genai.Client:
    """Create a Google GenAI client instance with the provided key."""
    return genai.Client(api_key=api_key)


def genai_generate_text_inline(
    client: genai.Client,
    model: str,
    system_rules: str,
    user_text: str,
    *,
    temperature: float = 0.1,
    max_tokens: int = DEFAULT_MAXTOK,
) -> str:
    """
    Call Gemini API (Gemma 3) with rules inlined at the top of a single **user** message.
    (Some Gemma endpoints reject `system_instruction`.)
    """
    combined = textwrap.dedent(f"""
        SYSTEM RULES (obey; do not echo):
        {system_rules.strip()}

        USER TASK:
        {user_text.strip()}
    """).strip()
    cfg = genai_types.GenerateContentConfig(
        temperature=float(temperature),
        max_output_tokens=int(max_tokens),
    )
    resp = client.models.generate_content(model=model, contents=combined, config=cfg)
    return strip_private_thoughts(getattr(resp, "text", "") or "").strip()


# =============================================================================
# Template Router — first-hit matches for common intents (bypass LLM)
# =============================================================================

_ALLOWED_TABLE = "walmart_enriched"
_ALLOWED_COLS = [
    "Store","Date","Weekly_Sales","Holiday_Flag","is_holiday",
    "Temperature","Fuel_Price","CPI","Unemployment",
    "year","month","day","quarter","day_of_week","week","week_start"
]
# Natural phrases → canonical identifiers
_SYNONYMS = {
    "weekly sales": "Weekly_Sales",
    "revenue": "Weekly_Sales",
    "sales": "Weekly_Sales",
    "holiday flag": "Holiday_Flag",
    "holiday": "is_holiday",
    "store id": "Store",
    "store number": "Store",
    "fuel price": "Fuel_Price",
    "cpi": "CPI",
    "unemployment rate": "Unemployment",
    "temperature": "Temperature",
    "walmart": "walmart_enriched",
    "walmart_sales": "walmart_enriched",
}
_NUMERIC_FIELDS = {"Weekly_Sales","Fuel_Price","Temperature","CPI","Unemployment"}

def _extract_years(text: str) -> List[int]:
    """Detect 2010/2011/2012 (dataset years)."""
    years = re.findall(r"\b(2010|2011|2012)\b", text)
    return sorted({int(y) for y in years})

def _extract_store(text: str) -> Optional[int]:
    """Detect 'store 1' / 'store #3' / 'for 2' patterns."""
    m = re.search(r"\bstore\s*#?\s*(\d{1,3})\b", text, flags=re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"\bfor\s+(\d{1,3})\b", text, flags=re.IGNORECASE)
    return int(m.group(1)) if m else None

def _extract_topn(text: str, default: int = 10) -> int:
    """Detect 'top 10/20'."""
    m = re.search(r"\btop\s*(\d{1,3})\b", text, flags=re.IGNORECASE)
    return int(m.group(1)) if m else default

def try_template(question: str) -> Tuple[Optional[str], Optional[str]]:
    """
    Return (sql, reason) if a template matches; else (None, None).
    Includes recipes for: monthly+MoM, holiday vs non-holiday avg, store trend+4wMA,
    top-N stores, monthly by year, DOW avg, correlation, YoY%, quantiles.
    """
    q = question.strip()
    ql = q.lower()
    years = _extract_years(ql)
    yfilter = ""
    if years:
        yfilter = f"WHERE year IN ({', '.join(map(str, years))})" if len(years) > 1 else f"WHERE year = {years[0]}"

    # Monthly totals with MoM%
    if ("monthly" in ql and ("mom" in ql or "month-over-month" in ql or "percent change" in ql)) or ("mom%" in ql):
        y = f" {yfilter}" if yfilter else ""
        sql = f"""
        WITH monthly AS (
          SELECT
            DATE_TRUNC('month', Date) AS month_start,
            SUM(Weekly_Sales)        AS total_sales
          FROM walmart_enriched
          {y}
          GROUP BY month_start
        )
        SELECT
          month_start,
          total_sales,
          100.0 * (total_sales - LAG(total_sales) OVER (ORDER BY month_start))
                  / NULLIF(LAG(total_sales) OVER (ORDER BY month_start), 0) AS mom_pct
        FROM monthly
        ORDER BY month_start
        """
        return sql, "template: monthly totals with MoM%"

    # Holiday vs non-holiday average
    if ("holiday" in ql and ("non-holiday" in ql or "vs" in ql or "compare" in ql)) and ("avg" in ql or "average" in ql):
        y = f" {yfilter}" if yfilter else ""
        sql = f"""
        SELECT
          is_holiday,
          AVG(Weekly_Sales) AS avg_sales,
          COUNT(*)          AS weeks
        FROM walmart_enriched
        {y}
        GROUP BY is_holiday
        ORDER BY is_holiday DESC
        """
        return sql, "template: average sales holiday vs non-holiday"

    # Store weekly trend + 4w moving average
    if ("weekly" in ql and "trend" in ql) or ("4-week" in ql or "4 week" in ql or "moving average" in ql):
        store = _extract_store(ql)
        if store is not None:
            year_clause = f" AND year IN ({', '.join(map(str, years))})" if years else ""
            sql = f"""
            SELECT
              week_start,
              SUM(Weekly_Sales)                                   AS weekly_sales,
              AVG(SUM(Weekly_Sales)) OVER (
                  ORDER BY week_start
                  ROWS BETWEEN 3 PRECEDING AND CURRENT ROW
              )                                                   AS ma_4w,
              BOOL_OR(is_holiday)                                 AS any_holiday
            FROM walmart_enriched
            WHERE Store = {store}{year_clause}
            GROUP BY week_start
            ORDER BY week_start
            """
            return sql, "template: store weekly trend with 4-week MA"

    # Top-N stores
    if ("top" in ql and "store" in ql) or ("top" in ql and "stores" in ql):
        topn = _extract_topn(ql, default=10)
        y = f" {yfilter}" if yfilter else ""
        sql = f"""
        SELECT
          Store,
          SUM(Weekly_Sales) AS total_sales
        FROM walmart_enriched
        {y}
        GROUP BY Store
        ORDER BY total_sales DESC
        LIMIT {topn}
        """
        return sql, "template: top-N stores by total sales"

    # Monthly totals by year (comparison)
    if "monthly" in ql and ("by year" in ql or "each year" in ql or "compare years" in ql):
        sql = """
        SELECT
          DATE_TRUNC('month', Date) AS month_start,
          year,
          SUM(Weekly_Sales)        AS total_sales
        FROM walmart_enriched
        GROUP BY month_start, year
        ORDER BY month_start, year
        """
        return sql, "template: monthly totals by year"

    # Day-of-week averages
    if ("day of week" in ql) or ("weekday" in ql) or ("dow" in ql):
        y = f" WHERE year IN ({', '.join(map(str, years))})" if years else ""
        sql = f"""
        SELECT
          day_of_week,
          AVG(Weekly_Sales) AS avg_sales,
          COUNT(*)          AS weeks
        FROM walmart_enriched
        {y}
        GROUP BY day_of_week
        ORDER BY day_of_week
        """
        return sql, "template: average sales by day_of_week"

    # Correlation (overall/by year) — detect presence of two numeric concepts loosely
    if any(w in ql for w in ["correlation","correlat","association","relationship"]):
        # default pair if just "correlation" is present → sales vs fuel
        a, b = "Weekly_Sales", "Fuel_Price"
        if "temperature" in ql: b = "Temperature"
        if "unemployment" in ql: b = "Unemployment"
        if "cpi" in ql: b = "CPI"
        by_year = ("by year" in ql) or ("per year" in ql) or ("each year" in ql)
        where_years = f" AND year IN ({', '.join(map(str, years))})" if years else ""
        if by_year:
            sql = f"""
            SELECT
              year,
              corr({a}, {b}) AS pearson_r,
              COUNT(*)        AS n
            FROM walmart_enriched
            WHERE {a} IS NOT NULL AND {b} IS NOT NULL{where_years}
            GROUP BY year
            ORDER BY year
            """
            return sql, f"template: correlation by year ({a} ~ {b})"
        else:
            sql = f"""
            SELECT
              corr({a}, {b}) AS pearson_r,
              COUNT(*)        AS n
            FROM walmart_enriched
            WHERE {a} IS NOT NULL AND {b} IS NOT NULL{where_years}
            """
            return sql, f"template: correlation ({a} ~ {b})"

    # YoY% by month
    if "yoy" in ql or "year over year" in ql or "year-over-year" in ql:
        where_year = f"WHERE a.year IN ({', '.join(map(str, years))})" if years else ""
        sql = f"""
        WITH m AS (
          SELECT DATE_TRUNC('month', Date) AS month_start, year, SUM(Weekly_Sales) AS total_sales
          FROM walmart_enriched
          GROUP BY month_start, year
        )
        SELECT
          a.month_start,
          a.year,
          a.total_sales,
          100.0 * (a.total_sales - b.total_sales) / NULLIF(b.total_sales, 0) AS yoy_pct
        FROM m a
        LEFT JOIN m b
          ON b.year = a.year - 1 AND b.month_start = a.month_start
        {where_year}
        ORDER BY a.month_start, a.year
        """
        return sql, "template: YoY% by month"

    # Quantiles (distribution)
    if "quantile" in ql or "percentile" in ql or "distribution" in ql:
        by_year = ("by year" in ql) or ("per year" in ql) or ("each year" in ql)
        if by_year:
            where_years = f"WHERE year IN ({', '.join(map(str, years))})" if years else ""
            sql = f"""
            SELECT
              year,
              quantile_cont(Weekly_Sales, 0.5)  AS p50,
              quantile_cont(Weekly_Sales, 0.9)  AS p90,
              quantile_cont(Weekly_Sales, 0.95) AS p95,
              COUNT(*)                          AS n
            FROM walmart_enriched
            {where_years}
            GROUP BY year
            ORDER BY year
            """
            return sql, "template: quantiles by year"
        else:
            where_years = f"WHERE year IN ({', '.join(map(str, years))})" if years else ""
            sql = f"""
            SELECT
              quantile_cont(Weekly_Sales, 0.5)  AS p50,
              quantile_cont(Weekly_Sales, 0.9)  AS p90,
              quantile_cont(Weekly_Sales, 0.95) AS p95,
              COUNT(*)                          AS n
            FROM walmart_enriched
            {where_years}
            """
            return sql, "template: quantiles overall"

    # No match
    return None, None


# =============================================================================
# Synonym & normalization (sqlglot) + small deterministic fixes
# =============================================================================

FORBIDDEN_SQL = re.compile(
    r"\b(insert|update|delete|drop|alter|create|attach|detach|pragma|call|copy|load|export|import|vacuum)\b",
    re.IGNORECASE,
)

def sql_is_select_only(sql: str) -> bool:
    """Reject DDL/DML and require a single statement starting with WITH/SELECT."""
    if FORBIDDEN_SQL.search(sql or ""):
        return False
    if not re.match(r"^\s*(--.*\n\s*)*(with|select)\b", sql or "", flags=re.IGNORECASE):
        return False
    if len([m.start() for m in re.finditer(";", sql or "")]) > 1:
        return False
    return True


def apply_synonym_replacements(sql: str) -> Tuple[str, List[str]]:
    """
    Replace natural phrases with exact identifiers, then fuzzy-correct single-word tokens to allowed columns/table.
    """
    notes: List[str] = []
    s = sql

    # Multiword synonyms (handles quoted/unquoted)
    for k, v in _SYNONYMS.items():
        s2 = re.sub(rf'"{re.escape(k)}"', v, s, flags=re.IGNORECASE)
        s3 = re.sub(rf"' {re.escape(k)} '", v, s2, flags=re.IGNORECASE)
        s4 = re.sub(rf"\b{re.escape(k)}\b", v, s3, flags=re.IGNORECASE)
        if s4 != s:
            notes.append(f"synonym: '{k}' → {v}")
            s = s4

    # Single-word fuzzy to allowed identifiers
    tokens = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", s))
    allowed_low = {c.lower(): c for c in _ALLOWED_COLS}
    for t in tokens:
        if t.lower() in allowed_low or t.lower() == _ALLOWED_TABLE.lower():
            continue
        cand = get_close_matches(t, _ALLOWED_COLS + [_ALLOWED_TABLE], n=1, cutoff=0.9)
        if cand:
            s_new = safe_word_replace(s, t, cand[0])
            if s_new != s:
                notes.append(f"fuzzy: '{t}' → {cand[0]}")
                s = s_new

    return s, notes


def normalize_with_sqlglot(sql: str) -> Tuple[str, List[str], Optional[str]]:
    """
    Parse & re-emit SQL using sqlglot (DuckDB dialect). Non-fatal: if parsing fails, return original + error note.
    """
    notes: List[str] = []
    try:
        expr = parse_one(sql, read="duckdb")
        if expr is None or expr.key not in {"select","with"}:
            return sql, notes, "Not a single SELECT/WITH statement."
        normalized = expr.sql(dialect="duckdb")
        if normalized != sql:
            notes.append("sqlglot: normalized for DuckDB")
        return normalized, notes, None
    except Exception as e:
        return sql, notes, f"sqlglot parse failed: {e}"


def ensure_group_by_for_month_start(sql: str) -> Tuple[str, List[str]]:
    """
    If an aggregate is present and 'month_start' is referenced without GROUP BY, add it automatically.
    """
    notes: List[str] = []
    if re.search(r"\bmonth_start\b", sql, re.IGNORECASE) and \
       re.search(r"\b(sum|avg|count|min|max)\s*\(", sql, re.IGNORECASE) and \
       not re.search(r"\bgroup\s+by\b", sql, re.IGNORECASE):
        notes.append("fix: added GROUP BY month_start")
        if re.search(r"\border\s+by\b", sql, re.IGNORECASE):
            sql = re.sub(r"(?i)\border\s+by\b", "GROUP BY month_start\nORDER BY", sql, count=1)
        else:
            sql = sql.rstrip().rstrip(";") + "\nGROUP BY month_start"
    return sql, notes


def autopatch_derived_time_identifiers(sql: str, err_msg: str) -> Tuple[str, List[str]]:
    """
    Replace unsupported derived identifier 'month_start' with DATE_TRUNC('month', Date) when it appears in errors/SQL.
    """
    changes: List[str] = []
    if re.search(r"\bmonth_start\b", err_msg, re.IGNORECASE) or re.search(r"\bmonth_start\b", sql, re.IGNORECASE):
        new_sql = safe_word_replace(sql, "month_start", "DATE_TRUNC('month', Date)")
        if new_sql != sql:
            changes.append("fix: 'month_start' → DATE_TRUNC('month', Date)")
            sql = new_sql
    return sql, changes


def autocorrect_table_and_columns(sql: str, err_msg: str) -> Tuple[str, List[str]]:
    """
    Heuristics when DuckDB reports missing table/column:
      • Force table name to walmart_enriched
      • Fuzzy-correct a missing column to the closest allowed column
    """
    changes: List[str] = []

    # Table correction after FROM/JOIN
    tables = set(re.findall(r"(?i)\bfrom\s+([a-zA-Z_][a-zA-Z0-9_]*)|\bjoin\s+([a-zA-Z_][a-zA-Z0-9_]*)", sql))
    flat_tables = {t for tup in tables for t in tup if t}
    for t in flat_tables:
        if t.lower() != _ALLOWED_TABLE.lower():
            sql = safe_word_replace(sql, t, _ALLOWED_TABLE)
            changes.append(f"fix: table '{t}' → '{_ALLOWED_TABLE}'")

    # Missing column from error message → fuzzy match
    m = re.search(r'(?i)(column|field|name)\s+[\'"]?([A-Za-z0-9_]+)[\'"]?\s+(does not exist|not found)', err_msg)
    if m:
        missing = m.group(2)
        cand = get_close_matches(missing, _ALLOWED_COLS, n=1, cutoff=0.6)
        if cand:
            sql = safe_word_replace(sql, missing, cand[0])
            changes.append(f"fix: column '{missing}' → '{cand[0]}'")
    return sql, changes


# =============================================================================
# NL→SQL via LLM (Gemma) and robust execution
# =============================================================================

def generate_sql_single_model(
    client: genai.Client, model: str, schema_text: str, question: str, *,
    max_tokens: int, raw_debug: Dict[str, Any]
) -> str:
    """
    Generate a single DuckDB SELECT (or WITH…SELECT) using the model.
    Fences/extra text are stripped; only the first WITH/SELECT statement is retained.
    """
    user_prompt = textwrap.dedent(f"""
    SCHEMA, SYNONYMS & STAT RECIPES:
    {schema_text}

    USER QUESTION:
    {question}

    TASK:
    Return DuckDB SQL ONLY (no explanations, no code fences), obeying the STRICT rules and recipes.
    """).strip()

    raw = genai_generate_text_inline(
        client, model, SQL_RULES, user_prompt,
        temperature=DEFAULT_TEMP_SQL, max_tokens=max_tokens
    )
    raw_debug["sql_raw"] = raw

    # Strip ```sql fences and keep the first WITH/SELECT block
    sql = re.sub(r"^```(?:sql)?\s*|\s*```$", "", raw, flags=re.IGNORECASE | re.DOTALL).strip()
    m = re.search(r"(?is)(with\s+.*?select\b.*|select\b.*)", sql)
    if m:
        sql = m.group(1).strip()
    return sql


def execute_with_repairs(
    con: duckdb.DuckDBPyConnection, sql: str, row_limit: int,
    *, client: genai.Client, model: str, max_tokens: int,
    raw_debug: Dict[str, Any]
) -> Tuple[pd.DataFrame, List[str], str]:
    """
    Execute with layered resilience:
      0) Synonym replacement
      0.5) sqlglot normalization (non-fatal)
      1) Validate SELECT-only; wrap LIMIT; run
      2) Autopatch derived identifiers (month_start)
      3) GROUP BY month_start fix
      4) One LLM repair pass (with error context)
      5) Heuristic table/column correction
    Returns (df, notes, final_sql_used).
    """
    notes: List[str] = []

    # 0) Synonyms
    sql_syn, syn_notes = apply_synonym_replacements(sql)
    notes.extend(syn_notes)

    # 0.5) Normalize (best-effort pretty print / dialect)
    sql_norm, n_notes, parse_err = normalize_with_sqlglot(sql_syn)
    notes.extend(n_notes)
    current_sql = sql_norm if not parse_err else sql_syn
    if parse_err:
        notes.append(parse_err)

    # 1) First attempt with SELECT-only validations
    try:
        if not sql_is_select_only(current_sql):
            raise ValueError("Validation failed: not a single SELECT/CTE or contains forbidden statements.")
        df = con.execute(f"SELECT * FROM ({current_sql.rstrip(';')}) AS sub LIMIT {int(row_limit)}").fetchdf()
        return df, notes, current_sql
    except Exception as e1:
        notes.append(f"first execution failed: {type(e1).__name__}: {e1}")

    # 2) Derived id autopatch (month_start)
    sql2, ch = autopatch_derived_time_identifiers(current_sql, notes[-1])
    if ch:
        notes.extend(ch)
        try:
            df = con.execute(f"SELECT * FROM ({sql2.rstrip(';')}) AS sub LIMIT {int(row_limit)}").fetchdf()
            notes.append("autopatch succeeded")
            return df, notes, sql2
        except Exception as e2a:
            notes.append(f"autopatch failed: {e2a}")
        current_sql = sql2

    # 3) GROUP BY fix for month_start (regex)
    sql3, g_notes = ensure_group_by_for_month_start(current_sql)
    if g_notes:
        notes.extend(g_notes)
        try:
            df = con.execute(f"SELECT * FROM ({sql3.rstrip(';')}) AS sub LIMIT {int(row_limit)}").fetchdf()
            notes.append("regex GROUP BY fix succeeded")
            return df, notes, sql3
        except Exception as e3b:
            notes.append(f"regex GROUP BY fix failed: {e3b}")
        current_sql = sql3

    # 4) One LLM repair attempt (short, structured)
    try:
        fix_user = textwrap.dedent(f"""
        You MUST NOT include chain-of-thought or <think> tags. Output final SQL only.

        Fix this DuckDB SQL. Return ONLY a single valid SELECT (or WITH … SELECT).

        ERROR:
        {notes[-1]}

        BROKEN_SQL:
        {current_sql}
        """).strip()

        fixed = genai_generate_text_inline(
            client, model, SQL_RULES, fix_user,
            temperature=DEFAULT_TEMP_SQL, max_tokens=max_tokens
        )
        raw_debug["sql_repair_raw"] = fixed
        fixed = re.sub(r"^```(?:sql)?\s*|\s*```$", "", fixed, flags=re.IGNORECASE | re.DOTALL).strip()
        if sql_is_select_only(fixed):
            try:
                df = con.execute(f"SELECT * FROM ({fixed.rstrip(';')}) AS sub LIMIT {int(row_limit)}").fetchdf()
                notes.append("LLM repair succeeded")
                return df, notes, fixed
            except Exception as e4:
                notes.append(f"LLM repair failed: {e4}")
                current_sql = fixed
        else:
            notes.append("LLM repair produced invalid SQL (not SELECT-only).")
    except Exception as e_llm:
        notes.append(f"LLM repair request failed: {e_llm}")

    # 5) Heuristic table/column correction
    fixed2, h_changes = autocorrect_table_and_columns(current_sql, notes[-1])
    if h_changes:
        notes.extend(h_changes)
    try:
        df = con.execute(f"SELECT * FROM ({fixed2.rstrip(';')}) AS sub LIMIT {int(row_limit)}").fetchdf()
        notes.append("heuristic fix succeeded")
        return df, notes, fixed2
    except Exception as e5:
        notes.append(f"heuristic fix failed: {e5}")

    # Give up; return empty
    return pd.DataFrame(), notes, current_sql


# =============================================================================
# Analysis summary (for explainer), and explanation call
# =============================================================================

def analyze_results(df: pd.DataFrame) -> Dict[str, Any]:
    """
    Produce a compact JSON summary for the explainer:
      • row_count, columns, sample_rows (stringified dates)
      • basic numeric aggregates for context
      • time ranges per datetime column
    """
    out: Dict[str, Any] = {
        "row_count": int(len(df)),
        "columns": list(df.columns),
        "sample_rows": [],
        "metrics": {},
        "time": {},
        "notes": [],
    }
    head_df = df.head(10).copy()
    for c in head_df.columns:
        if pd.api.types.is_datetime64_any_dtype(head_df[c]):
            head_df[c] = head_df[c].dt.strftime("%Y-%m-%d")
    out["sample_rows"] = head_df.to_dict(orient="records")

    num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    if num_cols:
        agg = {}
        for c in num_cols:
            s = df[c].dropna()
            if not s.empty:
                agg[c] = {"sum": float(s.sum()), "mean": float(s.mean()), "min": float(s.min()), "max": float(s.max())}
        out["metrics"] = agg

    date_cols = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]
    for dc in date_cols:
        s = df[dc].dropna()
        if not s.empty:
            out["time"][dc] = {"min": s.min().isoformat(), "max": s.max().isoformat()}

    if out["row_count"] >= ROW_LIMIT:
        out["notes"].append(f"Row cap hit at {ROW_LIMIT}; results truncated.")
    if df.empty:
        out["notes"].append("Empty result set.")
    return out


def explain_single_model(
    client: genai.Client, model: str, analysis_json: Dict[str, Any], *,
    max_tokens: int, raw_debug: Dict[str, Any]
) -> str:
    """
    Summarize the analysis JSON in 3 bullets (no chain-of-thought).
    We keep it short and business-oriented.
    """
    user_prompt = f"ANALYSIS JSON:\n{json_dumps_safe(analysis_json)}\n\nWrite 3 bullets:"
    try:
        resp = genai_generate_text_inline(
            client, model, EXPLAIN_RULES, user_prompt,
            temperature=DEFAULT_TEMP_EXP, max_tokens=max_tokens
        )
        raw_debug["explain_raw"] = resp
        return resp.strip() or "- No explanation generated."
    except Exception as e:
        raw_debug["explain_error"] = str(e)
        # Deterministic, terse fallback
        rc = analysis_json.get("row_count", 0)
        cols = analysis_json.get("columns", [])
        notes = analysis_json.get("notes", [])
        line1 = f"- Returned {rc} row(s); columns: {', '.join(map(str, cols))[:120]}."
        m    = analysis_json.get("metrics", {})
        if m:
            any_col = next(iter(m))
            stats = m[any_col]
            line2 = f"- Example metric {any_col}: sum={stats.get('sum'):.0f}, mean={stats.get('mean'):.0f}."
        else:
            line2 = "- No numeric metrics detected."
        line3 = f"- Notes: {', '.join(notes) if notes else 'none'}."
        return "\n".join([line1, line2, line3])


# =============================================================================
# Visualization — multi-series line, scatter, bar (auto heuristics)
# =============================================================================

def pick_numeric_series(cols: List[str]) -> List[str]:
    """
    Choose up to 3 numeric series to plot for time-series lines.
    Preference order:
      1) Names containing 'ma' (moving average)
      2) Names containing 'total' or 'sales'
      3) Names containing 'avg' or 'mean'
      4) Otherwise the first ones in order
    """
    priority = []
    for c in cols:
        cl = c.lower()
        score = (
            (3 if "ma" in cl or "moving" in cl else 0) +
            (2 if ("total" in cl or "sales" in cl) else 0) +
            (1 if ("avg" in cl or "mean" in cl) else 0)
        )
        priority.append((score, c))
    # Sort by score desc, then original order
    priority.sort(key=lambda x: (-x[0], cols.index(x[1])))
    return [c for _, c in priority][:3]


def build_chart(df: pd.DataFrame) -> Optional[alt.Chart]:
    """
    Chart rules:
      • Exactly 2 numeric cols + no date → scatter (X: first numeric, Y: second)
      • ≥1 date col + ≥1 numeric col:
          - If ≥2 numeric → multi-series line via transform_fold (up to 3 series)
          - Else → single line (date vs numeric)
      • Else if categorical + numeric → bar
    """
    if df.empty:
        return None

    date_cols = [c for c in df.columns if pd.api.types.is_datetime64_any_dtype(df[c])]
    num_cols  = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]
    non_num   = [c for c in df.columns if c not in num_cols]

    try:
        # Scatter: 2 numeric columns, no dates
        if len(num_cols) == 2 and not date_cols:
            x, y = num_cols
            return alt.Chart(df).mark_circle(opacity=0.65, size=60).encode(
                x=alt.X(f"{x}:Q", title=str(x)),
                y=alt.Y(f"{y}:Q", title=str(y)),
                tooltip=list(df.columns)
            ).interactive()

        # Time-series: line(s)
        if date_cols and num_cols:
            x = date_cols[0]
            if len(num_cols) >= 2:
                # Multi-series: pick up to 3 and fold into long form for colored lines
                series = pick_numeric_series(num_cols)
                folded = df[[x] + series].copy()
                chart = alt.Chart(folded).transform_fold(
                    series,
                    as_=['Series', 'Value']
                ).mark_line().encode(
                    x=alt.X(f"{x}:T", title=str(x)),
                    y=alt.Y("Value:Q", title="value"),
                    color=alt.Color("Series:N", title="series"),
                    tooltip=[x, "Series:N", "Value:Q"] + [c for c in df.columns if c not in [x] + series]
                ).interactive()
                return chart
            else:
                # Single-series line
                y = num_cols[0]
                return alt.Chart(df).mark_line().encode(
                    x=alt.X(f"{x}:T", title=str(x)),
                    y=alt.Y(f"{y}:Q", title=str(y)),
                    tooltip=list(df.columns)
                ).interactive()

        # Bar: categorical + numeric
        if non_num and num_cols:
            x = non_num[0]; y = num_cols[0]
            return alt.Chart(df).mark_bar().encode(
                x=alt.X(f"{x}:N", sort="-y", title=str(x)),
                y=alt.Y(f"{y}:Q", title=str(y)),
                tooltip=list(df.columns)
            ).interactive()
    except Exception:
        return None

    return None


# =============================================================================
# Streamlit UI — requested polish
# =============================================================================

st.title("🛒 Retail sales - Copilot BI")

with st.sidebar:
    st.subheader("Google Gemini API")
    api_key_env = os.getenv("GOOGLE_API_KEY", "")
    api_key_in  = st.text_input(
        "GOOGLE_API_KEY (masked)",
        value="•••••••" if api_key_env else "",
        type="password",
        help="Prefer setting the env var. This box is only for quick tests."
    )
    api_key = api_key_env if api_key_env else (api_key_in.strip() if api_key_in and api_key_in != "•••••••" else "")

    st.subheader("Model & Limits")
    model      = st.text_input("Model ID", value=DEFAULT_MODEL, help='e.g., "gemma-3-27b-it"')
    row_cap    = st.number_input("Row limit", 100, 100000, ROW_LIMIT, step=100)
    max_tokens = st.number_input("Max tokens / call", 256, 4000, DEFAULT_MAXTOK, step=64)

    st.subheader("Diagnostics (default OFF)")
    show_raw  = st.checkbox("Show Raw LLM Output", value=False)   # default OFF
    show_logs = st.checkbox("Show Notes (normalization/repairs)", value=False)  # default OFF

if not api_key:
    st.warning("Set GOOGLE_API_KEY env var or paste your key in the sidebar to enable model calls.")

# Data preview
st.subheader("Data")
df_src = read_walmart_csv("./data/walmart.csv")
if df_src.empty:
    st.error("Place your dataset at ./data/walmart.csv (rename your Kaggle file).")
    st.stop()

st.success(f"Loaded {len(df_src):,} rows · {df_src['Date'].min().date()} → {df_src['Date'].max().date()}")
st.dataframe(df_src.head(5), use_container_width=True)

# Engine
con = build_duckdb_from_df(df_src)
if con is None:
    st.error("DuckDB initialization failed (empty dataset).")
    st.stop()

schema_text = schema_prompt_text()

# Prepared questions — exactly the 3 requested (inject text only, do NOT run)
st.subheader("Prepared questions (click to insert; then press Ask)")
st.session_state.setdefault("prompt_text", "")

def inject(text: str):
    st.session_state["prompt_text"] = text

cols = st.columns(3)
cols[0].button("YoY% (2012)",
               on_click=inject,
               kwargs={"text": "For 2012, show monthly total sales with year-over-year percent change (YoY%)."})
cols[1].button("Top 10 stores (2010–2012)",
               on_click=inject,
               kwargs={"text": "Show the top 10 stores by total sales across 2010–2012."})
cols[2].button("Holiday vs. non-holiday (avg diff)",
               on_click=inject,
               kwargs={"text": "Compare average weekly sales for holiday weeks vs non-holiday weeks across all stores (2010–2012) and show the difference."})

# One-prompt form (button label “Ask” as requested)
st.subheader("Ask a question (one prompt)")
with st.form(key="one_prompt_form", clear_on_submit=False):
    user_q = st.text_input(
        "Question",
        key="prompt_text",
        placeholder="Example: Is there a correlation between fuel prices and weekly sales?"
    )
    run = st.form_submit_button("Ask")   # changed label

# History (no nested expanders)
if "history" not in st.session_state:
    st.session_state["history"] = []

if st.session_state["history"]:
    st.subheader("Previous runs")
    for i, m in enumerate(st.session_state["history"], start=1):
        with st.expander(f"Run #{i}: {m.get('question','(unknown)')}", expanded=False):
            st.markdown("**Explanation**")
            st.text((m.get("bullets") or "").strip() or "(no explanation)")
            tabs = st.tabs(["Results", "Visualization", "SQL", "Notes"] + (["Raw LLM Output"] if show_raw else []))
            with tabs[0]:
                if m.get("df") is not None:
                    st.dataframe(m["df"], use_container_width=True)
                else:
                    st.info("No result rows.")
            with tabs[1]:
                if m.get("chart") is not None:
                    st.altair_chart(m["chart"], use_container_width=True)
                else:
                    st.info("No chart.")
            with tabs[2]:
                st.code(m.get("sql") or "", language="sql")
                st.caption(m.get("sql_source",""))
            with tabs[3]:
                if show_logs and m.get("notes"):
                    st.write("\n".join(m["notes"]))
                else:
                    st.info("No notes.")
            if show_raw:
                with tabs[4]:
                    raw = m.get("raw")
                    if raw:
                        st.code(json.dumps(raw, ensure_ascii=False, indent=2))
                    else:
                        st.info("Raw output not stored for this run.")

# Execute on Ask
if run and (user_q or "").strip():
    if not api_key:
        st.error("Missing GOOGLE_API_KEY. Set env var or paste in the sidebar.")
        st.stop()

    question = (user_q or "").strip()
    raw_debug: Dict[str, Any] = {}
    sql_source = "LLM"

    # Initialize client once per run
    try:
        client = build_genai_client(api_key)
    except Exception as e:
        st.error(f"Failed to initialize Google GenAI client: {e}")
        st.stop()

    with st.spinner("Thinking…"):
        # A) Template router (first-hit, fastest path)
        templ_sql, templ_reason = try_template(question)
        if templ_sql:
            sql = textwrap.dedent(templ_sql).strip()
            sql_source = templ_reason
        else:
            # B) LLM SQL generation (with inline schema/rules)
            try:
                sql = generate_sql_single_model(
                    client=client, model=model, schema_text=schema_text, question=question,
                    max_tokens=int(max_tokens), raw_debug=raw_debug
                )
            except Exception as e:
                raw_debug["sql_error"] = f"{type(e).__name__}: {e}"
                sql = "SELECT Store, SUM(Weekly_Sales) AS total_sales FROM walmart_enriched GROUP BY Store ORDER BY total_sales DESC LIMIT 10"
                sql_source = "fallback: seed"

        # C) Execute with repairs (adds normalization & protections)
        df, notes, final_sql = execute_with_repairs(
            con, sql, int(row_cap),
            client=client, model=model, max_tokens=int(max_tokens),
            raw_debug=raw_debug
        )

        # D) Deterministic fallback if empty
        if df.empty:
            notes.append("Using deterministic fallback SQL.")
            final_sql = "SELECT Store, SUM(Weekly_Sales) AS total_sales FROM walmart_enriched GROUP BY Store ORDER BY total_sales DESC LIMIT 10"
            try:
                df = con.execute(final_sql).fetchdf()
            except Exception as e:
                notes.append(f"Fallback SQL failed unexpectedly: {e}")
                df = pd.DataFrame()

        # E) Analysis JSON for explainer
        analysis = analyze_results(df)

        # F) Explanation (same model, concise)
        bullets = explain_single_model(
            client=client, model=model, analysis_json=analysis,
            max_tokens=int(max_tokens), raw_debug=raw_debug
        )

        # G) Visualization (now supports multi-series lines)
        chart = build_chart(df)

    # Current run outputs
    st.markdown("### Explanation")
    st.text(bullets.strip() or "(no explanation)")

    st.markdown("### Results")
    st.dataframe(df, use_container_width=True)

    if chart is not None:
        st.markdown("### Visualization")
        st.altair_chart(chart, use_container_width=True)

    st.markdown("### SQL")
    st.code(final_sql, language="sql")
    st.caption(f"SQL Source: {sql_source}  •  Guardrails: SELECT-only · single statement · row cap {int(row_cap)}")

    if show_logs and notes:
        st.markdown("### Notes (normalization/repairs)")
        st.write("\n".join(notes))

    if show_raw and raw_debug:
        st.markdown("### Raw LLM Output")
        st.code(json.dumps(raw_debug, ensure_ascii=False, indent=2))

    # Downloads
    c1, c2 = st.columns(2)
    with c1:
        st.download_button("Download results.csv", df.to_csv(index=False).encode(), "results.csv", "text/csv", disabled=df.empty)
    with c2:
        st.download_button("Download query.sql", final_sql.encode(), "query.sql", "text/plain")

    # History persistence
    st.session_state["history"].append({
        "question": question,
        "bullets": bullets.strip() or "(no explanation)",
        "sql": final_sql,
        "sql_source": sql_source,
        "notes": notes,
        "raw": raw_debug if show_raw else None,
        "df": df if not df.empty else None,
        "chart": chart,
    })

# Footer (polished to match naming)
st.caption("Retail sales - Copilot BI • Gemma 3 (Google GenAI) • Template router + sqlglot hardening • Multi-series charts • No <think> output • One-prompt UX.")
