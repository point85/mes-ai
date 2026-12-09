## Introduction

MES AI is an open-source Manufacturing Execution System framework for teams that want to tailor MES workflows, integrations, and user experiences to their own operations. Instead of adapting your business to a fixed vendor product, MES AI provides a foundation you can extend with your own domain logic, plugins, and AI-assisted engineering workflows.  MES AI is designed as foundational code for Forward Deployed Engineers (FDEs) to modify in order to meet a specific customer's needs.

Key advantages include:
- No dependence on vendor licensing and proprietary roadmaps
- Workflows and integrations that can be quickly adapted to specific plant and business processes
- AI-assisted development and testing to accelerate delivery
- Greater control over release timing, feature priorities, and operational data

For setup and usage instructions, see [User Guide](docs/MES%20AI%20User%20Guide.pdf).  Details of the architecture can be found in [Architecture](docs/ARCHITECTURE.md).

Test drive the MES applications here, no authentication is required:
- [Design Time](http://134.199.238.219:5173)
- [Runtime](http://134.199.238.219:5176)
- [ERP Simulator](http://134.199.238.219:5174)
- [Equipment Simulator](http://134.199.238.219:5175) 

To run in a new tab, Ctrl+Click (Windows/Linux) / Cmd+Click (Mac). Please email comments or issues to point85.apps@gmail.com.

## MES AI Architecture Overview

MES AI is built around a FastAPI server, multiple Vite-based web clients, and a plugin-oriented extension model. The platform is designed to support ISA-95-style manufacturing workflows while staying practical for iterative development, simulation, and AI-assisted customization.  MES AI can be run on Linux, MacOS or Windows operating systems.

## System at a Glance

At the center of the system is the MES server in `server/src/mes`, which exposes a versioned REST API and WebSocket event stream. Around that core are several browser-based applications in `clients/` that support different user roles and development workflows:

- `clients/design_time`: the design-time application for configuring products, routes, dispositions, equipment, plugins, and other master data.
- `clients/run_time`: the runtime application for creating and processing WIP, dispatching work, recording inventory activity, and handling shop-floor execution.
- `clients/erp_simulator`: a simulator used to create and release operations requests and exercise ERP-style inbound and outbound flows.
- `clients/equipment_simulator`: a simulator used for equipment-centric development and testing.
- `clients/wip_client`: a focused shop-floor client for scanning, starting, and completing WIP (lots and units) in a single-screen workflow.
- `clients/inv_client`: a focused shop-floor client for executing inventory transactions

These applications communicate with the MES server over a versioned HTTP API, and runtime-facing workflows can also consume WebSocket events for near-real-time updates.

## High-Level Architecture
The diagram below is an overview of the clients and MES server achitecture:
![Architecture1](docs/architecture_part1.png)

The diagram below is an overview of the plugin achitecture:
![Architecture2](docs/architecture_part2.png) 

The diagram below is an overview of the backend achitecture:
![Architecture3](docs/architecture_part3.png)

The architecture follows a client-server model with clear separation between core execution logic, user interfaces, and integration points.

1. The FastAPI MES server owns the domain model, persistence, business rules, API surface, and event publication.
2. The Vite applications provide focused user experiences for engineering, operations, and simulation.
3. Plugins extend the platform without requiring direct modification of the core for every site-specific workflow or adapter.
4. PostgreSQL, SQL Server, and Oracle databases are supported, while SQLAlchemy and Alembic handle object mapping and schema evolution.

In practice, a typical flow looks like this: engineering users define products, process segments, equipment requirements, material requirements, and dispositions in the design-time client; an ERP-facing flow creates and releases operations requests; runtime users create or process lots and units against released work; server-side services update inventory, genealogy, dispatch queues, and event streams; and simulator applications make it possible to exercise the platform without external systems.

### Native SDK Bridge Sidecar

Some industrial systems — Apache Kafka, OPC-UA servers, proprietary historians, and certain ERP systems — are only accessible through vendor SDKs that are written in Java, C++, C#, or Go, with no production-quality Python bindings available. To integrate these systems without forking the MES server into a polyglot monolith, the platform uses a **native SDK bridge sidecar** pattern.

In this design the MES Python server spawns a small out-of-process helper — the sidecar — as a child subprocess on startup. The sidecar is implemented in whatever language the target SDK requires, exposes a minimal gRPC service over a loopback TCP port, and handles all SDK-specific concerns internally. The gRPC contract is language-neutral and consists of three operations: `HealthCheck` (polled by the server during startup to confirm readiness), `Publish` (called by the server to send a message or command to the external system), and `Subscribe` (a server-streaming RPC through which the sidecar pushes inbound records to the server as they arrive). The Python plugin translates each incoming record into a typed `MESEvent` and publishes it onto the internal event bus so any other part of the platform can react without knowing that a sidecar is involved.

The diagram below illustrates the general sidecar design:

![Native SDK Bridge Sidecar](docs/native_sdk_bridge_design.png)

## FastAPI MES Server

The MES server is the core of the platform. It is implemented with FastAPI and organized into domain-focused modules under `server/src/mes/core`. These modules cover areas such as operations requests, WIP, dispatch, material management, physical model, product definition, performance, authentication, and plugins.

Key responsibilities of the server include:

- Exposing REST endpoints for configuration, execution, inventory, dispatch, and reporting workflows.
- Managing lots, units, operations requests, material lots, inventory balances, and equipment state.
- Publishing domain events through an internal async event bus and surfacing selected events to clients over WebSocket.
- Running plugin lifecycle management so built-in and user plugins can register routes, event handlers, and integration behavior.
- Enforcing authentication and role-based access control across both API and UI-backed workflows.

The server is intentionally modular. Core services implement business rules, route modules expose those capabilities through HTTP endpoints, and shared framework pieces such as the event bus and plugin manager support extension without tightly coupling new behavior into the base platform.

## Vite Applications

MES AI uses multiple Vite applications so each workflow can evolve with minimal cross-coupling.

### Design-Time Client

The design-time app manages configuration-heavy workflows such as products, process definitions, dispositions, plugin management, and reference data. It uses React, TypeScript, React Router, TanStack Query, Axios, Zod, and React Hook Form to provide structured forms and API-driven screens.

In the material editor, filter the UoM choices by type; changing the filter
preserves the current selection until another unit is chosen.

#### Sampling plans

Install and enable the desired sampling plugins in Plugins, then use Sampling Plans
to create reusable plans and associate them with any number of materials. Enter AQL,
limiting quality, and risk values as percentages (for example, 1.5 for 1.5%).
Percentages are rounded to two or four decimal places for display; existing and
calculated values retain full precision until edited. The API stores fractions.
Enter a lot size to calculate sample size and acceptance criteria. The search is limited
to 10,000 sampled items and reports an error if no plan is found within that limit.
The Z1.4 Attribute Sampling Plan and Squeglia Zero-Acceptance Sampling Plan
plugins use binomial probabilities when the sample is at most 10% of the lot and
hypergeometric probabilities otherwise. The Z1.9 Variable Sampling Plan plugin
designs risk-based one-sided, unknown-standard-deviation variable plans and supports
manually configured one- or two-sided limits. For manual plans, enter the sample size and maximum
percent nonconforming (M); AQL is recorded for reference and does not determine them.
Assuming independent normal measurements, the manual calculation estimates the
relevant tail or tails using the finite-sample beta distribution of standardized
residuals and accepts when the unrounded total is at most M. These are custom
calculations, **not certified standard-table plans**, and results can differ from
Z1.9 tables. The configured sample size must not exceed the lot's sampling-unit
count; a mismatch is a configuration error, not an automatic pass.
The sampling-unit size uses the lot UoM; sample size is a count of sampling
units. Variable-plan limits and readings use a measurement UoM, which may differ
from the lot UoM. The system does not store, convert, or validate measurement
UoMs; ensure all readings and limits use the same unit.
Select a plan type first. In a Z1.4 attribute plan editor, **Test** can derive risk values
for a desired lot quantity, sample size, and acceptance and rejection numbers.
It uses the sampling unit size and limiting quality from the editor, calculates the tight
risk thresholds, and verifies that the custom calculation reproduces the desired
plan. Saving a successful test copies the results into the editor; save the plan
to persist them. Some requested plans cannot be reproduced at a given limiting
quality and are reported as errors.
For a Squeglia plan, **Test** calculates a suggested sample size when you enter
a lot quantity, leave the sample size blank, and click Execute. It uses the
editor's sampling unit size, limiting quality, and beta, then verifies the plan
and displays the resulting beta. Enter or edit a sample
size and execute the test to calculate beta.
Acceptance and rejection numbers are always 0 and 1. Save copies beta
to the editor; sample size is recalculated for each lot.
For a Z1.9 plan, **Test** evaluates an entered sample mean and sample standard
deviation using the current editor values. Risk-based tests also require lot size
and sampling unit size; manual tests use the configured sample size without
checking it against a lot. Manual one-sided tests estimate alpha at the reference AQL
using the normal model; manual plans do not determine limiting quality or beta without
a consumer-risk reference. Two-sided producer risk also depends on how quality is
distributed between the limits. This test neither saves the plan nor records an inspection.
Inventory QA holds lots with assigned plans until the cycle passes. Each receipt
starts a new cycle using the current lot quantity and plan settings. Failed
inspections quarantine the lot. Reopening Inventory QA after a completed or
failed cycle starts a new held re-test; an automatically quarantined lot is
released after all plans pass. While quarantined,
the lot cannot be edited, received, transferred, adjusted, consumed, or shipped;
only re-testing and release are allowed. Repeated quarantine requests are ignored.
Operator quarantines require an authorized manual release. Manual release can also
override an inspection hold and requires an audit comment. Confirmed infeasible
plans pass automatically without inspected units; configuration and calculation
errors remain pending.

Automatic inspection switching is not implemented.
Reinstall server dependencies and apply Alembic migrations before using this feature.

### Runtime Client

The runtime app focuses on active WIP, step processing, dispatch decisions, inventory movements, and hold or disposition handling. It uses the same core React and TypeScript stack as the design-time app, with TanStack Query and Axios handling server communication.

### ERP Simulator

The ERP simulator is a Vite app that exercises inbound planning and order-release scenarios without requiring a real ERP connection. It also exercises outbound reporting touch points.  It is useful for demos, development, and integration testing of operations-request flows.

### Equipment Simulator

The equipment simulator is a React and Vite application used to mimic equipment interactions in development environments. It supports fast feedback when validating server behavior and equipment-facing workflows.

### WIP Client

The WIP client focuses on the operator experience when executing transactions on lots and units being processed on a route.

### Inventory Client

The Inventory client focuses on the operator experience when executing transactions on lots and units at storage locations.

## Technology Stack

### Backend

- Python 3.12+
- FastAPI for the HTTP API and OpenAPI generation
- SQLAlchemy 2 async ORM for persistence
- Alembic for migrations
- Pydantic v2 and `pydantic-settings` for schemas and configuration
- PostgreSQL as the default database
- Uvicorn and `asyncio` for the ASGI runtime
- PyJWT-based token handling for authentication flows

The Python package also defines optional dependencies for protocol and integration scenarios such as OPC UA, MQTT, SAP, SQL Server, Oracle, Modbus, Redis, STOMP, and AVEVA historian integration work.

### Frontend

- React 19
- TypeScript 5
- Vite 6
- React Router
- TanStack Query
- Axios
- Tailwind CSS 4

The design-time, runtime, and ERP simulator apps use Headless UI and Heroicons for component styling. The design-time app additionally uses Zod, React Hook Form, Mermaid, and the React Hook Form resolver package to support richer authoring and visualization workflows.

### Quality and Developer Tooling

- Pytest and `pytest-asyncio` for server testing
- Playwright and pytest-based SQA flows for end-to-end browser coverage
- Ruff for linting and formatting in the Python codebase
- Pyright for type checking
- ESLint for the Vite applications

## Extension Model

One of the defining architectural choices in MES AI is the plugin model. Rather than treating integrations and custom workflows as hard-coded special cases, the system uses a plugin framework that can load built-in and user-defined plugins. Plugins can contribute REST endpoints, event handlers, equipment behavior, dispatch strategies, and other extension logic.

This matters because manufacturing implementations are rarely identical. Site-specific behavior, ERP mappings, equipment protocols, and workflow rules can be introduced through plugins while the core platform stays stable.

## Deployment and Operating Model

MES AI is developed as a multi-application workspace. The server runs as a FastAPI service, and each client runs as its own Vite application during development. In local workflows, simulators and user clients can be launched independently against the same server instance. This makes it straightforward to test design-time configuration, runtime execution, ERP release flows, and equipment-facing behavior side by side.

The default persistence model is PostgreSQL, with schema management handled through Alembic migrations and environment-driven configuration on the server side. SQL Server and Oracle are also supported for teams that need those platforms.

## Development Approach

MES AI was developed as an experiment in AI-assisted software delivery for industrial applications. The goal was to create a free and open-source MES framework that could be extended by end users with the help of modern coding agents and standard developer tools.

The implementation was built iteratively: expected MES capabilities were researched first, the architecture and technology stack were selected to support extensibility, and features were added in reviewable steps with human feedback guiding scope and direction.

AI-assisted testing was part of that process from the beginning. The project includes broad server-side unit test coverage along with end-to-end SQA coverage for key design-time and runtime workflows. The aim is not to claim that AI replaces engineering judgment, but to show that AI can materially improve the speed and reach of implementation, testing, and customization work.

## What's New
Changes in version 1.10.0:
- Implemented authentication for all clients of the MES server
- Fixed Dependabot vulnerabilities

Please send any comments or suggestions to point85.apps@gmail.com.