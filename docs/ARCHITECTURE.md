# MES AI Architecture

This document is the authoritative technical reference for the MES AI platform. It covers system structure, API design, authentication, the event bus, and configuration. See [README.md](../README.md) for the product overview and [docs/USER_GUIDE.md](USER_GUIDE.md) for end-user setup instructions.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Repository Layout](#2-repository-layout)
3. [Backend Structure](#3-backend-structure)
4. [Frontend Clients](#4-frontend-clients)
5. [Database Layer](#5-database-layer)
6. [REST API](#6-rest-api)
7. [WebSocket Event Stream](#7-websocket-event-stream)
8. [Event Bus](#8-event-bus)
9. [Plugin System](#9-plugin-system)
   - 9.1 [Plugin Discovery and Lifecycle](#91-plugin-discovery-and-lifecycle)
   - 9.2 [Manifest Format](#92-manifest-format)
   - 9.3 [Extension Point Types](#93-extension-point-types)
   - 9.4 [Built-in Protocol Plugins](#94-built-in-protocol-plugins)
   - 9.5 [Native SDK Bridge Pattern](#95-native-sdk-bridge-pattern)
   - 9.6 [Kafka Java Bridge — Reference Implementation](#96-kafka-java-bridge--reference-implementation)
   - 9.7 [Sampling Plans](#97-sampling-plans)
10. [Logging](#10-logging)
11. [Authentication and Authorization](#11-authentication-and-authorization)
12. [Configuration Reference](#12-configuration-reference)

---

## 1. System Overview

MES AI is a FastAPI-based Manufacturing Execution System framework. The server owns the domain model, business rules, persistence, and event publication. Multiple Vite/React browser clients provide focused user experiences for engineering, operations, and simulation. A plugin system extends the platform without modifying the core.

```
Browser Clients (Vite/React)
  dt-client   run-client   erp-sim   equip-sim
         |         |           |         |
         └─────────┴───────────┴─────────┘
                       HTTP / WebSocket
                            │
                     MES Server (FastAPI)
                     ┌──────┴──────┐
                   Core         Plugins
                  Domain       (system/user)
                     │
                  PostgreSQL / MSSQL / Oracle
```

---

## 2. Repository Layout

```
mes_ai/
├── server/              # Python FastAPI application
│   ├── src/mes/
│   │   ├── core/        # Domain modules (wip, dispatch, operations, ...)
│   │   ├── framework/   # Auth, DB, events, plugins, admin API
│   │   ├── adapters/    # ERP and protocol adapters
│   │   ├── config.py    # Pydantic-settings configuration
│   │   ├── main.py      # FastAPI app factory and lifespan
│   │   └── cli.py       # Plugin management CLI
│   ├── plugins/
│   │   ├── system/      # Built-in plugins (equipment, MQTT, historians, ...)
│   │   └── user/        # Site-specific user plugins
│   ├── alembic/         # Database migration scripts
│   └── tests/           # Unit and integration tests
├── clients/
│   ├── design_time/     # dt-client: configuration and master data
│   ├── run_time/        # rt-client: shop-floor execution
│   ├── erp_simulator/   # ERP inbound/outbound flow simulator
│   └── equipment_simulator/  # Equipment-facing behavior simulator
└── docs/                # Architecture, diagrams, user guide
```

---

## 3. Backend Structure

### 3.1 Domain Modules (`server/src/mes/core/`)

Each domain module follows the same layout:

| File | Purpose |
|------|---------|
| `models.py` | SQLAlchemy ORM models |
| `schemas.py` | Pydantic request/response schemas |
| `service.py` | Business logic |
| `routes.py` | FastAPI router |
| `events.py` | Typed event factory functions |

Domain modules: `wip`, `operations`, `dispatch`, `material`, `physical_model`, `product_def`, `performance`, `quality`, `data_collection`, `inventory`, `genealogy`, `uom`, `work_schedule`, `dashboard`, `demo`, `routing` (service-only, no REST routes).

### 3.2 Framework Modules (`server/src/mes/framework/`)

| Module | Purpose |
|--------|---------|
| `auth/` | Authentication, JWT, RBAC (see §11) |
| `db/` | SQLAlchemy async engine and session factory |
| `events/` | Internal pub/sub event bus and WebSocket gateway (see §8) |
| `plugin/` | Plugin lifecycle management |
| `admin/` | Server configuration API |
| `api/` | Shared response helpers and exception types |

---

## 4. Frontend Clients

### 4.1 Design-Time Client (`clients/design_time/`)

Manages configuration-heavy workflows: products, routes, dispositions, equipment, plugins, user administration, and server settings. It retains the full authentication administration workflow and local sign-in entry point.

### 4.2 Runtime Client (`clients/run_time/`)

Shop-floor execution: WIP creation and step processing, dispatch decisions, inventory movements, hold and disposition handling. Subscribes to the WebSocket event stream for near-real-time updates. When `AUTH_MODE=local`, operators sign in with their MES user accounts; API calls attach JWTs and refresh expired access tokens. The WebSocket authenticates with the access token before subscribing. With the default `AUTH_MODE=none`, no sign-in is required.

### 4.3 WIP and Inventory Clients (`clients/wip_client/`, `clients/inv_client/`)

These focused operator clients use the same local-user JWT login and refresh flow as the runtime client. Authenticated requests carry a Bearer access token, and expired tokens are refreshed automatically.

### 4.4 ERP Simulator (`clients/erp_simulator/`)

Exercises inbound planning and order-release scenarios and outbound reporting touch points without a real ERP connection. Sends a custom `X-MES-ERP-PLUGIN` header and authenticates its `/api/v1/erp/*` requests with a MES user assigned the `integration` role.

### 4.5 Equipment Simulator (`clients/equipment_simulator/`)

Mimics equipment interactions for development and integration testing of equipment-facing workflows.

---

## 5. Database Layer

- **ORM**: SQLAlchemy 2 async with `asyncpg` (PostgreSQL), or appropriate drivers for MSSQL / Oracle.
- **Migrations**: Alembic, managed via `alembic upgrade head` on server start (or manually).
- **Session**: One `AsyncSession` per request via a FastAPI dependency (`get_db_session`).
- **Supported engines**: PostgreSQL (default), SQL Server, Oracle.
- **Configuration**: `MES_DATABASE_URL` in `server/.env`. This setting is intentionally excluded from the admin settings API and must be set directly in the environment or `.env` file.

---

## 6. REST API

All routes are versioned under `/api/v1/`. The OpenAPI spec is available at `/docs` (Swagger UI) and `/redoc`.

### 6.1 Route Prefixes

| Prefix | Domain |
|--------|--------|
| `/api/v1/auth/` | Authentication and user management |
| `/api/v1/admin/config` | Server configuration (admin only) |
| `/api/v1/units/` | WIP units |
| `/api/v1/lots/` | WIP lots |
| `/api/v1/operations-requests/` | Operations requests |
| `/api/v1/dispatch/` | Dispatch strategies and evaluation |
| `/api/v1/sites/`, `/api/v1/areas/`, `/api/v1/work-cells/`, `/api/v1/equipment/`, `/api/v1/equipment-classes/` | Physical model and equipment |
| `/api/v1/materials/` | Material definitions |
| `/api/v1/suppliers/` | Supplier master records associated with materials and received material lots |
| `/api/v1/storage-locations/`, `/api/v1/inventory/` | Inventory balances and transactions |
| `/api/v1/uom/` | Units of measure |
| `/api/v1/dispositions/`, `/api/v1/operations-definitions/`, `/api/v1/process-segments/` | Product definitions and routings |
| `/api/v1/quality/` | Quality tests and results |
| `/api/v1/data/` | Data collection |
| `/api/v1/performance/` | Equipment performance and OEE |
| `/api/v1/work-schedules/` | Work schedules and shifts |
| `/api/v1/dashboard/` | Dashboard metrics |
| `/api/v1/erp/` | ERP adapter inbound/outbound |
| `/api/v1/plugins/` | Plugin management |
| `/api/v1/events/ws` | WebSocket event stream |
| `/api/v1/demo/` | Demo data seeding (development only) |
| `/health` | Server health and current auth mode |

`POST /api/v1/erp/sync/suppliers` upserts supplier records by ERP source and native supplier ID. The design-time client supports supplier CRUD and material supplier assignment. Materials and suppliers have a many-to-many relationship, with an optional preferred supplier on each material; received material lots reference the normalized supplier record. Suppliers assigned to a material or receipt lot cannot be deleted.

### 6.2 Dashboard Analytics

The Runtime dashboard exposes historical production and loss views through:

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/v1/dashboard/production-trends?days=30&equipment_id=&order_id=` | Daily good/reject/rework counts; includes OEE when scoped to one equipment |
| `GET` | `/api/v1/dashboard/loss-breakdown?days=7&equipment_id=` | Downtime by reason, quality loss by order, and production totals by shift date |
| `GET` | `/api/v1/dashboard/alert-rules` | List configured threshold rules |
| `POST` | `/api/v1/dashboard/alert-rules` | Create an OEE, scrap/rework-rate, or downtime threshold rule |
| `PATCH` | `/api/v1/dashboard/alert-rules/{rule_id}` | Enable or disable a rule |
| `DELETE` | `/api/v1/dashboard/alert-rules/{rule_id}` | Soft-delete a rule |
| `GET` | `/api/v1/dashboard/alerts` | Evaluate enabled rules and return currently active alerts |

Trend and order/shift breakdown counts use production counters, which are recorded by
`shift_date`; they are daily totals rather than sub-shift time series. Downtime alerts
use state-log timestamps and rolling minute windows. Dashboard alerts are evaluated
when requested and displayed in-app; this does not send email, SMS, or push notifications.

### 6.3 Response Envelope

All successful responses use a standard envelope:

```json
{ "status": "success", "data": <payload> }
```

List responses:

```json
{ "status": "success", "data": [...], "total": <int> }
```

### 6.4 Auth Endpoints

Defined in `server/src/mes/framework/auth/routes.py`. See §11 for full authentication documentation.

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/api/v1/auth/local/login` | Username/password login (local mode only) |
| `POST` | `/api/v1/auth/local/refresh` | Exchange refresh token for new access + refresh tokens |
| `GET` | `/api/v1/auth/me` | Current authenticated user profile and roles |
| `GET` | `/api/v1/auth/users` | List all active users (admin only) |
| `POST` | `/api/v1/auth/users` | Create a local user (admin only; blocked in OIDC mode) |
| `PUT` | `/api/v1/auth/users/{id}` | Update user profile or password (admin only) |
| `DELETE` | `/api/v1/auth/users/{id}` | Soft-delete user (admin only) |
| `GET` | `/api/v1/auth/roles` | List roles and permissions |
| `POST` | `/api/v1/auth/roles` | Create role (admin only) |

---

## 7. WebSocket Event Stream

The server exposes a WebSocket endpoint at `/api/v1/events/ws`. On connect, all server-side `MESEvent` objects are forwarded as JSON to every connected client.

**Client-side filtering**: After connecting, a client may send a subscribe message to receive only matching topics:

```json
{ "action": "subscribe", "topics": ["wip.unit.*", "dispatch.*"] }
```

If no subscribe message is sent, the client receives all events. Topic patterns follow dot-notation with `*` as a wildcard for a segment and all descendants (e.g. `wip.*` matches `wip.unit.moved`, `wip.lot.created`, etc.).

**MESEvent schema**:

```json
{
  "event_id": "<uuid>",
  "event_type": "wip.unit.moved",
  "source": "WIP-TRACK",
  "timestamp": "<ISO-8601>",
  "payload": { ... }
}
```

---

## 8. Event Bus

### 8.1 Purpose

The internal event bus decouples domain services from plugins, integrations, and the WebSocket gateway. Services publish typed events; handlers (plugins, the WS gateway, other services) subscribe without knowing about each other.

### 8.2 Implementation

`EventBus` is an in-process async pub/sub singleton in `server/src/mes/framework/events/bus.py`. It is available throughout the server as `from mes.framework.events import event_bus`.

**Publish**:

```python
await event_bus.publish(MESEvent(event_type="wip.unit.moved", source="WIP-TRACK", payload={...}))
```

**Subscribe**:

```python
event_bus.subscribe("wip.unit.*", my_async_handler)
```

### 8.3 Topic Matching

Topics use dot-notation. Subscription patterns support:

| Pattern | Matches |
|---------|---------|
| `wip.unit.moved` | Exact match only |
| `wip.unit.*` | Any event whose first two segments are `wip.unit` |
| `wip.*` | Any event under `wip.` (all depths) |
| `*` | All events |

### 8.4 Error Isolation

Handlers are invoked concurrently via `asyncio.gather`. A failing handler logs the error but does not affect other handlers or the publisher.

### 8.5 Transport Configuration

The current implementation is in-process only. The `MES_EVENT_BUS_TYPE` setting and the `EventBus` interface are designed to allow swapping the transport to Redis, Kafka, or NATS without changing publisher or subscriber code.

| `MES_EVENT_BUS_TYPE` | Description |
|----------------------|-------------|
| `memory` (default) | In-process; no external infrastructure; suitable for single-server deployments |
| `redis` | Distributed via Redis pub/sub; required when running multiple MES server instances that must share events across processes |

When `redis` is selected, `MES_REDIS_URL` must also be set (default: `redis://localhost:6379`).

These settings are editable from the dt-client **Admin → Settings** page under the **Event Bus** section. Changes are written to `server/.env` and require a server restart.

---

## 9. Plugin System

Plugins are Python packages discovered from two directories:

- `server/plugins/system/` — built-in platform plugins
- `server/plugins/user/` — site-specific user plugins

Each plugin has a `manifest.yaml` and a `plugin.py` implementing a `MESPlugin` subclass with `initialize()`, `start()`, and `stop()` lifecycle methods. Plugins can contribute FastAPI routes, event bus handlers, and integration logic.

Plugins are managed through the dt-client **Admin → Plugins** page or via the CLI:

```
python -m mes.cli plugin list
python -m mes.cli plugin install <plugin_id>
python -m mes.cli plugin enable <plugin_id>
python -m mes.cli plugin disable <plugin_id>
```

Plugin directories are configurable via `MES_PLUGIN_DIR` and `MES_PLUGIN_USER_DIR`.

---

### 9.1 Plugin Discovery and Lifecycle

The `PluginManager` (`server/src/mes/framework/plugin/manager.py`) runs through the following stages on server start:

```
discover → validate manifest → load module → initialize(config) → start() → [running]
                                                                                 │
                                                               disable / shutdown ↓
                                                                              stop() → unload
```

| Stage | Description |
|-------|-------------|
| **discover** | Scan plugin directories for `manifest.yaml` files |
| **validate** | Parse and Pydantic-validate the manifest; check `min_mes_version` |
| **load** | Import `plugin.py` as an isolated module namespace |
| **initialize** | Call `plugin.initialize(config)` — validate config, create resources |
| **start** | Call `plugin.start()` — open connections, start background tasks |
| **running** | Plugin handles events, serves routes, drives equipment |
| **stop** | Call `plugin.stop()` — cancel tasks, close connections |

Only plugins with `enabled: true` in their stored config are started. Plugins that fail `initialize` or `start` are marked as errored but do not prevent other plugins from loading.

The `PluginManager` clears `PluginInfo.error` before each enable attempt and after a successful load/start, so a previously errored plugin that is re-enabled shows a clean state.

---

### 9.2 Manifest Format

Every plugin directory must contain a `manifest.yaml`. Required fields:

```yaml
id: my-plugin              # kebab-case, unique across all plugins
name: My Plugin            # human-readable display name
version: "1.0.0"           # SemVer
description: >             # shown in the dt-client plugins list
  What this plugin does.
author: MES AI Contributors
category: equipment        # equipment | erp | historian | test | utility
origin: system             # system | user
min_mes_version: "0.1.0"

pip_dependencies:          # installed automatically on plugin enable
  - "some-library>=1.0"

parameters:                # each becomes a configurable setting in dt-client
  - name: host
    type: string           # string | integer | number | boolean
    description: Hostname or IP of the target system
    required: true
  - name: port
    type: integer
    required: false
    default: 502

extension_points:
  - type: equipment_driver # see §9.3
    name: my_plugin

permissions: []
required_core_permissions: []
event_subscriptions: []
dependencies: []           # other plugin IDs that must be started first
```

Parameter values are stored in the database and merged with manifest defaults at `initialize()` time. Plugins must not read environment variables for configuration — all config flows through the `config` dict passed to `initialize()`.

---

### 9.3 Extension Point Types

Defined in `ExtensionPointType` (`server/src/mes/framework/plugin/base.py`):

| Extension Point | Constant | Description |
|----------------|----------|-------------|
| `equipment_driver` | `EQUIPMENT_DRIVER` | Reads/writes tags and equipment state via a protocol (OPC-UA, Modbus, MQTT, …) |
| `equipment_state_model` | `EQUIPMENT_STATE_MODEL` | Defines a state machine (e.g. PackML, SEMI E10) and transition rules |
| `erp_inbound` | `ERP_INBOUND` | Ingests production orders, materials, suppliers, BOMs from an ERP |
| `erp_outbound` | `ERP_OUTBOUND` | Reports completions, consumption, and quality to an ERP |
| `test_equipment` | `TEST_EQUIPMENT` | Receives test results from lab or inline test systems |
| `dispatch_strategy` | `DISPATCH_STRATEGY` | Custom WIP routing / dispatch algorithm |
| `operation_hook` | `OPERATION_HOOK` | Pre/post hooks around WIP step transitions |
| `data_processor` | `DATA_PROCESSOR` | Transforms or enriches raw data collection records |
| `report_generator` | `REPORT_GENERATOR` | Produces scheduled or on-demand reports |
| `rest_endpoint` | `REST_ENDPOINT` | Contributes additional FastAPI routes to the server |
| `event_handler` | `EVENT_HANDLER` | Reacts to internal MES events via the event bus |
| `native_sdk_bridge` | `NATIVE_SDK_BRIDGE` | Bridges a native-language SDK (C++, C#, Java) via a gRPC sidecar process — see §9.5 |

A plugin may declare multiple extension points in its manifest when it fulfils more than one role (e.g. an ERP plugin that registers both `erp_inbound` and `erp_outbound`).

---

### 9.4 Built-in Protocol Plugins

System plugins are in `server/plugins/system/`:

| Plugin ID | Protocol / SDK | Extension Point |
|-----------|---------------|-----------------|
| `opcua-equipment` | OPC-UA | `equipment_driver` |
| `modbus-equipment` | Modbus TCP / RTU | `equipment_driver` |
| `mqtt-equipment` | MQTT | `equipment_driver` |
| `mqtt-counters` | MQTT production counters | `data_processor` |
| `stomp-jms` | STOMP → JMS broker | `equipment_driver` |
| `aveva-historian` | AVEVA Historian REST | `equipment_driver` |
| `mock-equipment` | In-memory simulation | `equipment_driver` |
| `packml-availability` | PackML state model | `equipment_state_model` |
| `semi-e10-availability` | SEMI E10 state model | `equipment_state_model` |
| `packml-opcua-counters` | OPC-UA + PackML counters | `data_processor` |
| `sap-s4hana-erp` | SAP S/4HANA OData | `erp_inbound`, `erp_outbound` |
| `oracle-cloud-erp` | Oracle Cloud Fusion REST | `erp_inbound`, `erp_outbound` |
| `file-drop-test-results` | File-drop test results | `test_equipment` |
| `kafka-java-bridge` | Apache Kafka Java SDK | `native_sdk_bridge` |

---

### 9.5 Native SDK Bridge Pattern

Some factory data sources only ship a vendor SDK written in C++, C#, or Java with no HTTP or Python API. The **native SDK bridge** pattern solves this without forcing a Python re-implementation of the SDK.

#### Architecture

A thin bridge process is written in the native language. It wraps the vendor SDK and exposes a gRPC service on loopback (`127.0.0.1`). The MES Python plugin is a gRPC client that manages the bridge subprocess lifetime and translates bridge messages into MES events.

```
┌─────────────────────────────────────────────────────────────────────┐
│  MES Server Host                                                     │
│                                                                      │
│  ┌─────────────────────────┐    gRPC (127.0.0.1:<port>)             │
│  │  Python Plugin          │ ◄─────────────────────────┐            │
│  │  (MESPlugin subclass)   │                           │            │
│  │  asyncio + grpcio-aio   │                    ┌──────┴──────────┐ │
│  └──────────┬──────────────┘                    │ Bridge Process  │ │
│             │ event_bus.publish()               │ C++ / C# / Java │ │
│             ▼                                    │ (vendor SDK)    │ │
│  ┌──────────────────────┐                       └──────┬──────────┘ │
│  │  MES Event Bus       │                              │            │
│  └──────────────────────┘                     vendor protocol       │
└──────────────────────────────────────────────────────┼─────────────┘
                                                        │
                                                   Factory Equipment
```

The bridge process is launched as a **child subprocess** by the plugin's `start()` call via `asyncio.create_subprocess_exec`. Its stdout and stderr are piped back to the MES Python logger. If the bridge exits unexpectedly it is restarted automatically. The gRPC channel binds to `127.0.0.1` only — it is never reachable from outside the host.

#### `NativeSdkBridgePlugin` base class

`server/src/mes/framework/plugin/base.py` provides `NativeSdkBridgePlugin`, an intermediate abstract base class between `MESPlugin` and concrete bridge plugins:

| Method / Property | Purpose |
|-------------------|---------|
| `bridge_command() → list[str]` | **Abstract.** Returns the command + args to start the bridge (e.g. `["java", "-jar", "…"]`) |
| `bridge_address → str` | gRPC target, default `127.0.0.1:50051`. Override to match `bridge_command()` `--port` |
| `bridge_startup_timeout_sec → float` | Seconds to wait for bridge health (default 30). Override for slow JVM/CLR startup |
| `_start_bridge()` | Protected. Launches the subprocess; starts stdout/stderr drain + monitor task |
| `_stop_bridge()` | Protected. Cancels monitor task; sends SIGTERM then SIGKILL if needed |
| `_monitor_bridge()` | Internal coroutine. Logs bridge output; auto-restarts on non-zero exit code |

Concrete plugins call `_start_bridge()` / `_stop_bridge()` from their own `start()` / `stop()` implementations and add the gRPC channel + business logic around those calls.

#### Proto contract

Both the Python plugin and the native bridge implement the same `.proto` file, which is the single source of truth for the RPC interface. The file lives in the plugin's `proto/` directory and is copied into the Maven/CMake source tree for compilation.

Python stubs are generated once via:

```bash
pip install grpcio-tools
python proto/generate_stubs.py
```

Java stubs are generated automatically during `mvn package` via the `protobuf-maven-plugin`.

#### Decision guide

| Scenario | Recommended approach |
|----------|---------------------|
| C / C++ SDK with a C-ABI `.dll` / `.so` | `ctypes` or `cffi` in-process — no sidecar needed |
| C# / .NET SDK with business logic | gRPC sidecar (`bridge_command = ["dotnet", "MyBridge.dll", …]`) |
| Java SDK (any) | gRPC sidecar (`bridge_command = ["java", "-jar", "bridge.jar", …]`) |
| Fire-and-forget telemetry only | Re-use existing `mqtt-equipment` or `stomp-jms` — add a thin forwarder in the native language |

---

### 9.6 Kafka Java Bridge — Reference Implementation

`server/plugins/system/kafka_java_bridge/` is the reference implementation of the native SDK bridge pattern. It connects the MES to Apache Kafka using the **official Apache Kafka Java SDK** (`org.apache.kafka:kafka-clients`).

#### Directory layout

```
kafka_java_bridge/
├── __init__.py
├── manifest.yaml               # plugin declaration
├── plugin.py                   # Python gRPC client (KafkaJavaBridgePlugin)
├── proto/
│   ├── kafka_bridge.proto      # gRPC service contract (source of truth)
│   ├── generate_stubs.py       # generates kafka_bridge_pb2*.py
│   ├── __init__.py
│   ├── kafka_bridge_pb2.py     # generated — do not edit
│   └── kafka_bridge_pb2_grpc.py# generated — do not edit
└── bridge/                     # Java Maven project
    ├── pom.xml
    └── src/main/
        ├── proto/
        │   └── kafka_bridge.proto  # Maven copy for protobuf-maven-plugin
        └── java/com/point85/mes/bridge/
            ├── KafkaBridgeServer.java      # entry point, gRPC Netty server
            └── KafkaBridgeServiceImpl.java # Subscribe / Publish / HealthCheck RPCs
```

#### gRPC service contract

```protobuf
service KafkaBridge {
  rpc Subscribe   (SubscribeRequest) returns (stream KafkaMessage);
  rpc Publish     (PublishRequest)   returns (PublishResponse);
  rpc HealthCheck (HealthRequest)    returns (HealthResponse);
}
```

| RPC | Type | Description |
|-----|------|-------------|
| `Subscribe` | Server-streaming | Opens a `KafkaConsumer`, streams every record as a `KafkaMessage` |
| `Publish` | Unary | Produces one message via `KafkaProducer`, returns partition + offset |
| `HealthCheck` | Unary | Verifies broker connectivity; used by Python plugin during startup polling |

#### Data flow

```
Kafka broker
    │  KafkaConsumer.poll()  (Java, apache kafka-clients SDK)
    ▼
KafkaBridgeServiceImpl.subscribe()
    │  proto KafkaMessage (topic, partition, offset, key, value, headers)
    ▼  gRPC server-streaming on 127.0.0.1:50051
KafkaJavaBridgePlugin._consume_loop()
    │  MESEvent(event_type=<mes_event_type>, source="kafka_java_bridge:<topic>",
    │           payload={topic, partition, offset, key, value, headers})
    ▼
event_bus.publish()
    │
    ├─► WebSocket gateway  →  browser clients
    └─► subscribed MES plugins / core handlers
```

The `mes_event_type` parameter (default `data.collected`) controls which MES event topic is used, so the same plugin can feed equipment state, quality results, or production counts depending on configuration.

#### Build and install

```bash
# 1 — Build the Java fat-jar (requires Java 17+ and Maven 3.8+)
mvn -f server/plugins/system/kafka_java_bridge/bridge/pom.xml clean package -q
# Output: bridge/target/kafka-bridge-1.0.0-shaded.jar

# 2 — Generate Python gRPC stubs (once per proto change)
pip install grpcio-tools
python server/plugins/system/kafka_java_bridge/proto/generate_stubs.py

# 3 — Install and enable the plugin
python -m mes.cli plugin install kafka-java-bridge \
    --param bridge_jar=/opt/mes/.../kafka-bridge-1.0.0-shaded.jar \
    --param bootstrap_servers=broker1:9092,broker2:9092 \
    --param topics='["equipment.events","quality.results"]' \
    --param consumer_group=mes-factory-floor \
    --param mes_event_type=data.collected

python -m mes.cli plugin enable kafka-java-bridge
```

#### Runtime behaviour

- The plugin's `start()` launches `java -jar kafka-bridge.jar --port 50051 --bootstrap-servers …` as a child process.
- It polls `HealthCheck` every 0.75 s (up to `startup_timeout_sec`, default 60) until the JVM and `KafkaConsumer` are ready.
- A `Subscribe` streaming RPC is opened; each received Kafka record is published on the MES event bus.
- If the stream drops (network blip, broker restart), the Python consumer loop reconnects automatically after 5 s.
- If the Java process exits unexpectedly, `NativeSdkBridgePlugin._monitor_bridge()` restarts it after 3 s.
- `stop()` cancels the consumer task, closes the gRPC channel, then terminates the Java process.

#### Adapting for other Java or C# SDKs

To use a different vendor SDK:

1. Replace `KafkaBridgeServiceImpl.java` with a class that wraps the vendor SDK.
2. Extend or replace the `.proto` service definition to match the vendor's data model.
3. Regenerate stubs on both sides.
4. In `plugin.py`, override `bridge_command()` and adapt `_on_kafka_message()` to the new message type.

The `NativeSdkBridgePlugin` base class, subprocess monitor, and health-poll logic require no changes.

---

### 9.7 Sampling Plans

Evaluating acceptance sampling plans requires computing the **Operating Characteristic (OC) curve**—which maps a lot's true fraction defective ($p$) to its probability of acceptance ($P_a$)—and solving for the sample size ($n$) and acceptance criteria ($c$ or $k$).

### 1. Attribute Sampling Plans (Pass/Fail)

For an attribute plan defined by lot size $N$, sample size $n$, and acceptance number $c$ (where $Ac = c$ and $Re = c + 1$):

#### Exact OC Curve: Hypergeometric Distribution

Used when sampling without replacement from a finite lot ($n/N > 0.10$). Let $D = \lfloor N \cdot p \rfloor$ be the total number of defective items in the lot:

$$P_a(p) = \sum_{d=0}^{c} \frac{\binom{D}{d} \binom{N - D}{n - d}}{\binom{N}{n}}$$

#### Large-Lot Approximation: Binomial Distribution

Used when the lot is large relative to the sample ($n/N \le 0.10$, typical for ANSI/ASQ Z1.4 and Squeglia $c=0$):

$$P_a(p) = \sum_{d=0}^{c} \binom{n}{d} p^d (1 - p)^{n - d}$$

* **Special Case — Squeglia $c = 0$ Plans:** When $c = 0$, the Binomial formula simplifies to:

$$P_a(p) = (1 - p)^n$$



To guarantee a Consumer's Risk $\beta$ (typically $\beta = 0.10$) at a Limiting Quality ($LQ$ or $RQL = p_2$), the required sample size is solved directly as:

$$n = \left\lceil \frac{\ln(\beta)}{\ln(1 - p_2)} \right\rceil$$



#### Sparse-Defect Approximation: Poisson Distribution

Used when $n$ is large and $p$ is small ($n \ge 20, p \le 0.05$). Let $\lambda = n \cdot p$:

$$P_a(p) = \sum_{d=0}^{c} \frac{(np)^d e^{-np}}{d!}$$

#### Two-Point Design Algorithm (Solving for $n$ and $c$)

To design a custom plan anchored at Producer's Risk ($\alpha$ at $AQL = p_1$) and Consumer's Risk ($\beta$ at $RQL = p_2$):

1. Initialize $c = 0$.
2. Find the smallest sample size $n_{min}$ that satisfies the consumer risk constraint: $P_a(p_2 \mid n, c) \le \beta$.
3. Find the largest sample size $n_{max}$ that satisfies the producer risk constraint: $P_a(p_1 \mid n, c) \ge 1 - \alpha$.
4. If $n_{min} \le n_{max}$, select $n = n_{min}$ (to minimize inspection cost) and terminate.
5. Otherwise, increment $c \leftarrow c + 1$ and repeat from Step 2.

---

### 2. Variable Sampling Plans (Continuous Measurements)

Variable plans (such as **ANSI/ASQ Z1.9** and **ISO 3951**) assume the measured quality characteristic $X \sim \mathcal{N}(\mu, \sigma^2)$ follows a normal distribution. Instead of counting defects, you compute a quality index ($Z$-score) from the sample mean $\bar{x}$ and sample standard deviation $s$, and compare it against an acceptability constant $k$.

#### Acceptance Criteria (The $k$-Method)

Given sample measurements $x_1, x_2, \dots, x_n$:

$$\bar{x} = \frac{1}{n}\sum_{i=1}^{n} x_i, \qquad s = \sqrt{\frac{1}{n-1}\sum_{i=1}^{n} (x_i - \bar{x})^2}$$

* **Single Lower Specification Limit ($LSL$):**

$$Z_{LSL} = \frac{\bar{x} - LSL}{s} \ge k$$


* **Single Upper Specification Limit ($USL$):**

$$Z_{USL} = \frac{USL - \bar{x}}{s} \ge k$$


* **Double Specification Limits ($LSL$ and $USL$, Form 2 / M-Method):**
When both limits apply simultaneously, convert $Z_{LSL}$ and $Z_{USL}$ into estimated lot percent defective ($\hat{p}_L$ and $\hat{p}_U$) using the Beta distribution (or normal approximation for large $n$) and verify that their sum does not exceed the Maximum Allowable Percent Defective ($M$):

$$\hat{p}_L + \hat{p}_U \le M$$



#### Exact OC Curve: Non-Central $t$-Distribution ($\sigma$ Unknown)

For a true lot fraction defective $p$, the true process offset in standard deviations is $z_p = \Phi^{-1}(1 - p)$, where $\Phi^{-1}$ is the inverse standard normal CDF.

Because $\frac{\sqrt{n}(\bar{x} - LSL)}{s}$ follows a **non-central $t$-distribution** with $\nu = n - 1$ degrees of freedom and non-centrality parameter $\delta = \sqrt{n} \cdot z_p$:

$$P_a(p) = 1 - F_{t}\!\left(k\sqrt{n} \;\middle\vert{}\; \nu = n - 1,\; \delta = \sqrt{n}\,\Phi^{-1}(1 - p)\right)$$

*(Note: When process standard deviation $\sigma$ is known and stable, $s$ is replaced by $\sigma$, and the OC curve simplifies to the standard normal CDF: $P_a(p) = \Phi\!\left(\sqrt{n}[\Phi^{-1}(1 - p) - k]\right)$).*

#### Two-Point Design Algorithm (Solving for $n$ and $k$)

Given $(p_1, 1 - \alpha)$ and $(p_2, \beta)$, let $z_{p_1} = \Phi^{-1}(1 - p_1)$, $z_{p_2} = \Phi^{-1}(1 - p_2)$, $z_{\alpha} = \Phi^{-1}(1 - \alpha)$, and $z_{\beta} = \Phi^{-1}(1 - \beta)$:

1. **Initial Analytical Estimate (Normal Approximation):**

$$k = \frac{z_{p_1} z_{\beta} + z_{p_2} z_{\alpha}}{z_{\alpha} + z_{\beta}}$$


$$n_{\text{known }\sigma} = \left(\frac{z_{\alpha} + z_{\beta}}{z_{p_1} - z_{p_2}}\right)^2, \qquad n_{\text{unknown }\sigma} = \left\lceil n_{\text{known }\sigma} \left(1 + \frac{k^2}{2}\right) \right\rceil$$


2. **Exact Refinement (Non-Central $t$):**
Using $n = n_{\text{unknown }\sigma}$ as a starting point, use root-finding (e.g., Brent's method) to solve for the exact $k$ that satisfies the producer's risk equation:

$$F_{t}\!\left(k\sqrt{n} \;\middle\vert{}\; \nu = n - 1,\; \delta = \sqrt{n}\,z_{p_1}\right) = \alpha$$


3. **Verify Consumer's Risk:**
Evaluate $P_a(p_2)$ using that $k$. If $P_a(p_2) > \beta$, increment $n \leftarrow n + 1$ and repeat Step 2 until $P_a(p_2) \le \beta$.

### Implementation Summary

| Plan Type | Acceptance Rule | OC Curve CDF Function |
| --- | --- | --- |
| **Attribute (Finite Lot)** | $d \le c$ | `hypergeom.cdf(c, N, int(N*p), n)` |
| **Attribute (Large Lot)** | $d \le c$ | `binom.cdf(c, n, p)` |
| **Squeglia $c = 0$** | $d = 0$ | `(1 - p) ** n` |
| **Variable ($\sigma$ Unknown)** | $(\bar{x} - LSL)/s \ge k$ | `1 - nct.cdf(k * sqrt(n), df=n-1, nc=sqrt(n) * norm.ppf(1 - p))` |
| **Variable ($\sigma$ Known)** | $(\bar{x} - LSL)/\sigma \ge k$ | `norm.cdf(sqrt(n) * (norm.ppf(1 - p) - k))` |

---

## 10. Logging

Server logs are written to `server/logs/<MES_LOG_FILE>` with rotation. Console output is controlled by `MES_LOG_TO_CONSOLE`.

| Setting | Default | Description |
|---------|---------|-------------|
| `MES_LOG_LEVEL` | `WARNING` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL` |
| `MES_LOG_FILE` | `mes_server.log` | Log filename inside `server/logs/` |
| `MES_LOG_MAX_BYTES` | `10485760` | Max file size before rotation (10 MB) |
| `MES_LOG_BACKUP_COUNT` | `5` | Number of rotated files to retain |
| `MES_LOG_TO_CONSOLE` | `true` | Mirror log output to stdout |

Log level and file name are editable from dt-client **Admin → Settings** under the **Logging** section.

---

## 11. Authentication and Authorization

### 11.1 Auth Modes

The server supports three authentication modes, controlled by `MES_AUTH_MODE` in `server/.env` or the environment. The default in server settings is `none`; authentication is opt-in. The Windows development launcher `run-server.ps1` always runs its server with `none`, regardless of the configured mode. It listens on all interfaces and must only be used in a trusted development environment:

| Mode | Description | Use Case |
|------|-------------|----------|
| `none` | All requests are accepted without credentials. A synthetic `dev-admin` user with full permissions is injected into every request. | Local development only. **Never use in production.** |
| `local` | Username/password authentication. Credentials are stored in the MES database (PBKDF2-SHA256 hashed). JWTs are issued on login. | Air-gapped environments, evaluation installs, small internal deployments. |
| `oidc` | Authentication is delegated to an external OpenID Connect Identity Provider (IdP). JWTs are issued after the IdP flow completes. Users are provisioned Just-in-Time. | Production deployments with enterprise SSO (Keycloak, Okta, Azure AD, Auth0, etc.). |

The `AUTH_MODE` is also exposed by the `GET /health` endpoint so browser clients can discover the mode at startup without requiring credentials:

```json
{ "status": "ok", "auth_mode": "local", "event_bus": "memory", ... }
```

The design-time, runtime, WIP, inventory, and ERP simulator clients support local-user JWT authentication. In `local` mode, protected REST APIs require a Bearer access token and apply their RBAC permission checks. ERP integration routes require `erp.integration`; the seeded `integration` role grants `erp.*`. The ERP simulator's `X-MES-ERP-PLUGIN` header selects an adapter and does not replace authentication.

### 11.2 Local Mode Flow

1. User submits credentials to `POST /api/v1/auth/local/login`.
2. Server verifies the PBKDF2-SHA256 password hash stored in `users.hashed_password`.
3. Server returns a JWT access token (short-lived, default 15 min) and a refresh token (long-lived, default 7 days).
4. Browser clients store both tokens in `localStorage`.
5. Every subsequent API request carries the access token as `Authorization: Bearer <token>`.
6. Client interceptors transparently refresh expired access tokens via `POST /api/v1/auth/local/refresh`.

On first boot with an empty users table, the server auto-seeds a default `admin` / `admin` user. **Change this password immediately in any non-development environment.**

Creating local users while `AUTH_MODE=oidc` is blocked by the server with an explicit error.

### 11.3 OIDC Mode Flow

1. Browser is redirected to the IdP's authorization endpoint.
2. IdP authenticates the user and redirects to `MES_OIDC_REDIRECT_URI` with an authorization code.
3. The server exchanges the code for an ID token, validates it against `MES_OIDC_ISSUER`.
4. The server reads the claim named by `MES_OIDC_ROLE_CLAIM` (default `groups`) to map IdP groups to MES roles.
5. If no matching MES user exists for the IdP `sub` + `iss` combination, one is created Just-in-Time (JIT provisioning). No password is stored.
6. The server issues its own MES JWT; from this point the token lifecycle is the same as local mode.

OIDC user records carry `idp_subject` (the IdP `sub` claim) and `idp_issuer` (the IdP `iss` claim) instead of `hashed_password`.

#### §11.3.1 Permission Wildcards

Permissions use dot-notation with wildcard support:

| Permission string | Grants |
|-------------------|--------|
| `*` | All permissions (admin) |
| `wip.*` | All WIP permissions |
| `*.read` | All read permissions across every domain |
| `wip.unit.move` | Exact permission only |

#### §11.3.2 Built-in Roles

| Role | Permissions |
|------|-------------|
| `admin` | `["*"]` — full access |
| `engineer` | `physical_model.*`, `product_def.*`, `production.order.*`, `dispatch.*`, `material.*`, `data_collect.*`, `performance.*`, `wip.read`, `plugin.read` |
| `operator` | `wip.*`, dispatch read/execute, data read/collect, material read/consume, inventory read/create/consume, performance read, physical model read, product definition read, production order read |
| `viewer` | `*.read` — read-only across all domains |
| `integration` | `erp.*` — ERP adapter/simulator endpoints |

#### §11.3.3 Default Roles and Seeding

Default roles and their permissions are seeded at server startup by `AuthService.seed_default_roles()`. Seeding is idempotent; existing system roles receive any newly required default permissions without removing custom permissions.

### 11.4 JWT Structure

Access token payload:

```json
{
  "sub":         "<user-uuid>",
  "username":    "alice",
  "roles":       ["engineer"],
  "permissions": ["wip.*", "dispatch.read", ...],
  "exp":         <unix-timestamp>,
  "iat":         <unix-timestamp>,
  "type":        "access"
}
```

Permissions are flattened into the token so that `require_permission()` route guards do not need a database round-trip.

Signing algorithm is controlled by `MES_ALGORITHM` (default `HS256`; `HS384`, `HS512`, `RS256` also supported).

### 11.5 Browser Client Authentication

The design-time, runtime, WIP, inventory, and ERP simulator clients read `auth_mode` from `GET /health` on startup. Behaviour per mode:

| `auth_mode` | Client behaviour |
|-------------|---------------------|
| `none` | No sign-in is required; this remains the default. |
| `local` | A local-user login is required. Clients send Bearer tokens and refresh expired access tokens; failed refresh returns the client to its sign-in screen. |
| `oidc` | Browser clients can use an existing MES JWT session; complete OIDC sign-in from a client configured for OIDC. |

Tokens are stored in `localStorage` under keys `mes_access_token` and `mes_refresh_token`, and are shared across clients on the same origin. Signing out clears the stored tokens.

#### Service accounts and integrations

Create a dedicated local MES user for each integration, then assign the built-in `integration` role through **Admin → Users** or the auth API. The role grants `erp.*` for ERP simulator and adapter endpoints. Other service accounts should receive a custom role containing only the permissions their integration needs. Non-browser integrations obtain access/refresh tokens from `POST /api/v1/auth/local/login`, send `Authorization: Bearer <access_token>`, and refresh through `POST /api/v1/auth/local/refresh`; keep the service account password in the integration's server-side secret store, never in browser source or configuration shipped to clients.

When authentication is enabled, the runtime WebSocket client first sends `{"action":"authenticate","token":"<access_token>"}` and then subscribes to event topics. The server validates the access token and active MES user before registering the connection. In `none` mode the existing unauthenticated WebSocket workflow remains available.

### 11.6 Settings Page — Auth Configuration

Authentication settings are configurable from the dt-client **Admin → Settings** page (`GET`/`PATCH /api/v1/admin/config`). Settings are persisted to `server/.env` and take effect after a server restart (a banner is shown after saving).

#### Authentication section

| Label | Env var | Type | Description |
|-------|---------|------|-------------|
| Authentication Mode | `MES_AUTH_MODE` | Select | `none` / `local` / `oidc` |
| JWT Secret Key | `MES_SECRET_KEY` | Password (masked) | Signs all JWTs. Must be changed from the default in production. |
| JWT Algorithm | `MES_ALGORITHM` | Select | `HS256` / `HS384` / `HS512` / `RS256` |
| Access Token Expiry (minutes) | `MES_ACCESS_TOKEN_EXPIRE_MINUTES` | Number | How long access tokens remain valid. Default: 15. |
| Refresh Token Expiry (days) | `MES_REFRESH_TOKEN_EXPIRE_DAYS` | Number | How long refresh tokens remain valid. Default: 7. |

#### OIDC Settings section

These settings are only relevant when `MES_AUTH_MODE=oidc`.

| Label | Env var | Type | Description |
|-------|---------|------|-------------|
| OIDC Issuer URL | `MES_OIDC_ISSUER` | Text | IdP discovery URL (e.g. `https://auth.company.com/realms/mes`) |
| OIDC Client ID | `MES_OIDC_CLIENT_ID` | Text | Client ID registered with the IdP |
| OIDC Client Secret | `MES_OIDC_CLIENT_SECRET` | Password (masked) | Client secret. Write-only once saved. |
| OIDC Scopes | `MES_OIDC_SCOPES` | Text | Comma-separated scopes. Default: `openid,profile,email` |
| OIDC Role Claim | `MES_OIDC_ROLE_CLAIM` | Text | JWT claim carrying the user's groups/roles. Default: `groups` |
| OIDC Redirect URI | `MES_OIDC_REDIRECT_URI` | Text | OAuth callback URL registered with the IdP |

`MES_DATABASE_URL` and database pool settings are intentionally excluded from the settings API and must be configured directly in `server/.env` or the host environment.

### 11.7 Auth Recovery

If authentication is misconfigured and access to the dt-client is lost:

1. Edit `server/.env` directly and set `MES_AUTH_MODE=none`.
2. Restart the MES server.
3. Open dt-client — the login gate is bypassed.
4. Reconfigure authentication in **Admin → Settings**.

The helper script `reset-auth.ps1` (Windows) or `reset-auth.sh` (Linux/macOS) automates step 1.

---

## 12. Configuration Reference

All settings are loaded by `pydantic-settings` from environment variables prefixed with `MES_` or from `server/.env`. In-memory values are frozen at process start; changes to `.env` require a server restart.

| Env var | Default | Description |
|---------|---------|-------------|
| `MES_DATABASE_URL` | `postgresql+asyncpg://postgres:postgres@localhost:5432/mes_ai` | SQLAlchemy async database URL. **Excluded from settings API.** |
| `MES_DB_POOL_SIZE` | `20` | SQLAlchemy connection pool size. **Excluded from settings API.** |
| `MES_DB_MAX_OVERFLOW` | `10` | Max overflow connections above pool size. **Excluded from settings API.** |
| `MES_DB_ECHO` | `false` | Log all SQL statements (debug only). **Excluded from settings API.** |
| `MES_AUTH_MODE` | `none` | Authentication mode: `none`, `local`, or `oidc`. |
| `MES_SECRET_KEY` | `CHANGE_ME_IN_PRODUCTION` | JWT signing secret. Masked in settings API. |
| `MES_ALGORITHM` | `HS256` | JWT signing algorithm. |
| `MES_ACCESS_TOKEN_EXPIRE_MINUTES` | `15` | Access token lifetime in minutes. |
| `MES_REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh token lifetime in days. |
| `MES_OIDC_ISSUER` | _(empty)_ | OIDC provider issuer URL. |
| `MES_OIDC_CLIENT_ID` | _(empty)_ | OIDC client ID. |
| `MES_OIDC_CLIENT_SECRET` | _(empty)_ | OIDC client secret. Masked in settings API. |
| `MES_OIDC_SCOPES` | `openid,profile,email` | OIDC token scopes. |
| `MES_OIDC_ROLE_CLAIM` | `groups` | JWT claim for role/group mapping. |
| `MES_OIDC_REDIRECT_URI` | _(empty)_ | OIDC OAuth callback URI. |
| `MES_EVENT_BUS_TYPE` | `memory` | Event bus transport: `memory` or `redis`. |
| `MES_REDIS_URL` | `redis://localhost:6379` | Redis URL (used when `EVENT_BUS_TYPE=redis`). |
| `MES_LOG_LEVEL` | `WARNING` | Log verbosity: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `MES_LOG_FILE` | `mes_server.log` | Log filename inside `server/logs/`. |
| `MES_LOG_MAX_BYTES` | `10485760` | Log file size before rotation (bytes). |
| `MES_LOG_BACKUP_COUNT` | `5` | Number of rotated log files to keep. |
| `MES_LOG_TO_CONSOLE` | `true` | Mirror log output to stdout. |
| `MES_PLUGIN_DIR` | `plugins/system` | System plugin directory path. |
| `MES_PLUGIN_USER_DIR` | `plugins/user` | User plugin directory path. |
