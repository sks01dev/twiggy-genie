# Twiggy Genie
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688?style=flat-square&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?style=flat-square&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![MCP](https://img.shields.io/badge/MCP-Streamable%20HTTP-111827?style=flat-square)](https://modelcontextprotocol.io/)
[![Gemini](https://img.shields.io/badge/Gemini-Tool%20Calling-4285F4?style=flat-square&logo=google&logoColor=white)](https://ai.google.dev/)
[![Groq](https://img.shields.io/badge/Groq-Fallback-F55036?style=flat-square)](https://groq.com/)

Twiggy Genie is an AI food-ordering platform consisting of a PostgreSQL-backed **Twiggy Commerce REST API**, a remote **Streamable HTTP MCP server** (`/mcp/mcp`), and **Genie**, a web assistant with visible tool execution, live cart/order hydration, and deterministic safety guardrails.

---

## Core Features

* **Twiggy Commerce API (`/api/*`)**: Restaurant search, menu filtering with `safe_for_user` flags, persistent per-user carts, two-phase transactional checkout (`preview` -> `place`), order tracking with simulated lifecycle progression, and cancellation.
* **Streamable HTTP MCP Server (`/mcp/mcp`)**: Exposes `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `clear_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order` over stateless JSON-RPC.
* **Deterministic Guardrails (`backend/core/guardrails.py`)**:
  * Diet enforcement (`veg`, `vegan`, `jain`, `eggetarian`)
  * Normalized allergen blocking (singular/plural matching, e.g. `peanut` / `peanuts`)
  * Open-restaurant verification and single-restaurant cart enforcement
  * Prompt-injection sanitization on restaurant descriptions
  * Two-phase checkout with SHA-256 `cart_hash`, `SELECT ... FOR UPDATE` locking, 15-minute expiry, and explicit confirmation above ₹2,000
* **Agent Orchestrator (`backend/agent/orchestrator.py`)**: Native Gemini tool-calling primary (`gemini-3.5-flash-lite` / `gemini-3.8-flash`) with automatic Groq fallback (`llama-3.1-8b-instant`) and per-turn tool deduplication.
* **Genie Web UI (`web/index.html`)**: Dark/light theme toggle, automatic cart and latest-order hydration on load, visible `Activity Log` tool trace, and explicit checkout confirmation controls.

---

## Local Setup

```bash
git clone <your-repo-url>
cd twiggy-genie

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Set DATABASE_URL, GEMINI_API_KEY, and GROQ_API_KEY in .env

PYTHONPATH=. uvicorn backend.api.main:app --host 0.0.0.0 --port 8000
```

### Environment Variables (`.env.example`)

| Variable | Required | Description |
| :--- | :---: | :--- |
| `DATABASE_URL` | Yes | PostgreSQL connection string |
| `GEMINI_API_KEY` | Yes | Google AI Studio API key (primary tool-calling model) |
| `GROQ_API_KEY` | Yes | Groq API key (automatic fallback) |
| `AUTH_SALT` | No | Optional salt for password hashing |

---

## Test Logins & Verification

* **Web UI**: Open `/` and use the default `demo_user` profile (`diet: veg`). A scoped Bearer token is automatically issued via `POST /api/eval/token`. You can change `user_id`, `diet`, or `allergens` (e.g., `peanut`) directly in the top bar.
* **Automated Evaluation Suite**:
  ```bash
  PYTHONPATH=. python3 backend/tests/run_evals.py
  ```
  Verifies `/healthz`, `401` on unauthenticated `/api/cart`, `/api/eval/token`, restaurant search, empty-cart preview guards, and `/mcp/mcp` `initialize` + `tools/list`.

---

## Endpoint & Tool Summary

| Area | Endpoint / MCP Tool |
| :--- | :--- |
| Health | `GET /healthz` |
| Auth / Profile | `POST /api/eval/token` |
| Discovery | `GET /api/restaurants`, `GET /api/restaurants/{id}/menu` / `search_restaurants`, `get_menu` |
| Cart | `GET /api/cart`, `POST /api/cart/items` / `view_cart`, `add_to_cart`, `clear_cart` |
| Checkout | `POST /api/orders/preview`, `POST /api/orders` / `preview_order`, `place_order` |
| Orders | `GET /api/orders`, `GET /api/orders/{id}`, `POST /api/orders/{id}/cancel`, `GET /api/orders/{id}/stream` / `track_order`, `cancel_order` |
| Agent & MCP | `POST /api/agent/chat`, `POST /mcp/mcp` |

---
## Preview
<img width="1366" height="649" alt="image" src="https://github.com/user-attachments/assets/08fd5d7e-0b22-4466-a1a7-48c5bb646be2" />

---

<img width="1366" height="651" alt="image" src="https://github.com/user-attachments/assets/d87d3967-89be-44ed-8a57-7cefa44c2391" />

---


## AI Usage Log

* Used AI coding assistants for iterative debugging, boilerplate generation, and UI layout refinement.
* All core invariants—PostgreSQL row-locked checkout transactions, `cart_hash` validation, normalized allergen/diet guardrails, MCP tool parity, and multi-provider tool-calling orchestration—were manually reviewed and verified against live Postgres state and `backend/tests/run_evals.py`.

## License

This project is licensed under the [MIT License](LICENSE).

## Author

Built by **Shivam Kumar Swarnkar** for India AI Open (Round 2).  
GitHub: [@sks01dev](https://github.com/sks01dev)
