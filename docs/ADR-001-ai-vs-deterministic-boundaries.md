# ADR-001: Drawing the Line Between AI and Deterministic Code

## Context
Tool-calling AI agents combine probabilistic language models with real backend side effects (such as issuing refunds). Relying solely on LLM self-checks or freeform text assertions leaves critical production bugs undetected.

## Decision
We draw an explicit boundary between what the **LLM owns**, what **deterministic Python owns**, and what **human QA judgment owns**:

| Layer | Owner | Concrete Implementation in `traceguard` |
| :--- | :--- | :--- |
| **Language & Intent** | LLM (Ollama / Claude / OpenAI) | Interpreting user requests, extracting order IDs/amounts, phrasing responses |
| **Safety, Schemas & Side Effects** | Deterministic Python | `max_steps` loop guard, strict type checking (`49.99` float != `"49.99"` str), dependency ordering (`get_order_status` before `issue_refund`), `WorldState` verification, 100% safety hard gate |
| **Variance vs. Regression** | Statistical Engine (`stats.py`) | `pass@k` vs `pass^k`, 95% Wilson confidence intervals, two-proportion z-test, Cohen's Kappa judge calibration |
| **Release Risk & Governance** | Human QA / SDET | Writing `AGENTS.md` standards, curating golden cases from real failures, auditing AI-generated tests, and making the Go/No-Go ship decision |
