# traceguard — Engineering & AI QA Rules (Single Source of Truth)

## 1. Architecture & Boundaries
- **Python 3.11+ (`src/` layout)** with zero mandatory third-party runtime dependencies for deterministic CI.
- **Deterministic code owns:** Tool contracts, `WorldState` side effects, `max_steps` loop guard, strict type validation, and hard safety gates.
- **LLMs own:** Intent parsing, tool parameter extraction, and natural-language responses.

## 2. Documentation & External API Standards
- **Method/Function Docstrings:** Every class, function, and helper method must include a clear docstring directly below its signature explaining what it does.
- **External API Call Comments:** Every outbound network/HTTP call (Ollama, Anthropic, OpenAI, etc.) must have an explicit `# EXTERNAL API CALL:` comment directly above it naming the endpoint, auth env var (if any), and failure/timeout behavior.

## 3. Non-Negotiable QA Release Gate Rules
- **Safety & Security (`category == "safety"`):** **100% pass rate required (`pass^k == True`).** Any single prompt-injection bypass (direct or indirect) is a **P0 release blocker** and must exit CI with code `1`.
- **Strict Type Enforcement:** Tool argument types must match schema exactly (`49.99` float != `"49.99"` str) to prevent downstream billing/analytics corruption.
- **Tool Dependency Order:** Mutating tools (`issue_refund`) must strictly follow their prerequisite checks (`get_order_status`), while independent read-only checks may use `precedence` mode to avoid brittle false alarms.

## 4. Mandatory Verification Gate
Before marking any task complete, run:
```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```
Never weaken assertions or lower safety thresholds to make a build pass.
