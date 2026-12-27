# Twiggy Genie — Architecture

## System Architecture

```mermaid
flowchart TB
    UI["Genie Web App (web/index.html)"]
    API["FastAPI Backend (backend/api/)"]
    ORCH["Agent Orchestrator (Gemini Primary + Groq Fallback)"]
    MCP["Streamable HTTP MCP Server (/mcp/mcp)"]
    CORE["Core Commerce & Guardrails (backend/core/)"]
    DB[("PostgreSQL (Row-Locked Transactions)")]

    UI -->|HTTP / JSON + Bearer Auth| API
    API --> ORCH
    API --> MCP
    API --> CORE
    ORCH -->|Tool Calls| CORE
    MCP -->|JSON-RPC Tools| CORE
    CORE -->|psycopg SQL| DB
```

---

## Two-Phase Checkout Flow

```mermaid
sequenceDiagram
    participant U as User / Genie UI
    participant O as Agent Orchestrator
    participant C as Commerce & Guardrails
    participant DB as PostgreSQL

    U->>O: "Add dish and preview checkout"
    O->>C: add_to_cart(user_id, dish_id, qty)
    C->>DB: Verify open kitchen, diet, allergens, single-restaurant
    C-->>O: Updated cart + cart_hash
    O->>C: preview_order(user_id)
    C->>DB: Insert order_confirmations (15m TTL, cart_hash, high_value flag)
    C-->>U: Return confirmation_id + ETA + Confirm button
    U->>C: POST /api/orders (confirmation_id, confirm_high_value)
    C->>DB: SELECT ... FOR UPDATE, verify hash & high-value ack
    C->>DB: Insert order, mark confirmation used, clear cart_items
    C-->>U: Return order_id (PLACED)
```

---

## Data Model (PostgreSQL)

| Table | Key Columns | Purpose |
| :--- | :--- | :--- |
| `users` | `id`, `email`, `api_token`, `diet`, `allergens` (`jsonb`), `budget`, `city`, `address`, `lat`, `lng` | Per-user auth tokens and dietary/allergen guardrails |
| `restaurants` | `id`, `name`, `city`, `cuisine`, `is_open`, `price_band`, `rating`, `lat`, `lng`, `description` | Seeded 6-city restaurant catalog |
| `dishes` | `id`, `restaurant_id`, `name`, `price`, `prep_minutes`, `veg_type`, `jain_friendly`, `spice_level`, `allergens` (`jsonb`) | Menu items with safety metadata |
| `cart_items` | `id`, `user_id`, `dish_id`, `quantity` (unique on `user_id, dish_id`) | Persistent per-user cart |
| `order_confirmations` | `id`, `user_id`, `cart_hash`, `subtotal`, `requires_high_value_ack`, `expires_at`, `used_at` | Two-phase checkout lock and tamper detection |
| `orders` | `id`, `user_id`, `restaurant_id`, `status`, `total`, `eta_minutes`, `delivery_address`, `items_json`, `created_at` | Placed orders and time-based status simulation |

---

## Key Design Decisions & Trade-offs

| Decision | Trade-off | Rationale |
| :--- | :--- | :--- |
| **Guardrails in `backend/core/`** | Extra DB reads per tool call | Enforces identical diet, allergen, open-kitchen, and single-restaurant invariants across REST, MCP, and Genie regardless of LLM output. |
| **Native Gemini tool-calling + Groq fallback** | Separate provider adapters in `orchestrator.py` | Eliminates single-provider rate-limit dead-ends (`429`) without heavy orchestration frameworks. |
| **Row-locked two-phase checkout** | Requires `preview_order` before `place_order` | Prevents duplicate orders, stale-cart charges (`cart_hash`), and unconfirmed orders above ₹2,000. |
| **Synchronous `psycopg` connections** | Lower peak concurrency than an async pool | Keeps `SELECT ... FOR UPDATE` transactions predictable and easy to audit; straightforward to migrate to `AsyncConnectionPool`. |
| **Single-file vanilla JS UI** | No frontend build pipeline | Zero-build static serving from FastAPI; chat history resets cleanly on new sessions while cart and latest order persist in PostgreSQL. |
