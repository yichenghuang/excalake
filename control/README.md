# Excalake Control UI

The visual frontend dashboard for the **Excalake** personal data warehouse, built with **React**, **TypeScript**, and **Vite**.

---

## Architecture Overview

The frontend operates as a single-page application (SPA) focused on interactive SQL analysis, lakehouse catalog exploration, and visual data ingestion:

* **Worksheet & Conversation Interface (`QueryTerminal.tsx`)**:
  A modern, conversational query workspace providing persistent query history within the session, schema autocompletion, execution timers, result preview tables, and the ability to materialize query results into governed Iceberg tables ("Save as Table").
* **Contextual Accordion Sidebar**:
  Dual-section sidebar providing an interactive **Table Explorer** (hierarchical tree for catalogs, databases, schemas, and columns) alongside a session **Query History** tracker.
* **Data Explorer (`DatabaseExplorer.tsx`)**:
  Deep-dive metadata inspection interface featuring breadcrumb chip navigation, schema column listings, virtualized sample data tables (`VirtualTable.tsx` / AG Grid), and Iceberg snapshot time-travel inspection.
* **Ingestion Pipelines (`JobBuilder.tsx` & `CSVImport.tsx`)**:
  Visual pipeline wizards to extract data from external databases (PostgreSQL, MySQL, SQLite) or CSV files and load them into local or Polaris Iceberg tables.
* **Session Security (`DatabaseSessionContext.tsx`)**:
  Maintains volatile, in-memory credential state and workspace authorization tokens (`window.__sessionToken`) without writing sensitive connection parameters to disk.

---

## Development Environment Setup

This project uses **Volta** to pin Node.js and **pnpm** as its primary package manager.

### Prerequisites

Ensure [Volta](https://volta.sh/) and [pnpm](https://pnpm.io/) are installed:
```bash
# Install Volta (optional, for Node version management)
curl https://get.volta.sh | bash

# Enable pnpm via Corepack
corepack enable && corepack prepare pnpm@latest --activate
```

### Installation

Navigate to the `control` directory and install dependencies:
```bash
cd control
pnpm install
```

### Running the Development Server

Start the local development server:
```bash
pnpm run dev
```

The application is served at [http://localhost:3000](http://localhost:3000).

* **API Proxying**: Vite is configured in `vite.config.ts` to automatically proxy `/api` and `/app` requests to the compute backend running at `http://localhost:8000`.

### Building for Production

Compile and bundle the production assets:
```bash
pnpm run build
```

The build output is emitted directly into `compute/src/dist/`, allowing the backend Python engine to serve the complete UI when started with `EXCALAKE_UI=true`.

To preview the built production bundle locally:
```bash
pnpm run preview
```

---

## Directory Structure

```
control/
├── package.json               # Scripts & dependencies (React 18, Vite 5, AG Grid)
├── pnpm-lock.yaml             # Pinned dependency lockfile
├── tsconfig.json              # TypeScript compiler settings
├── vite.config.ts             # Vite server, proxy, and build destination config
├── index.html                 # Application HTML entry point
├── openapi.yaml               # Client-side API contract specification
└── src/
    ├── main.tsx               # Application bootstrap
    ├── App.tsx                # Shell layout & tab switcher
    ├── context/
    │   └── DatabaseSessionContext.tsx  # In-memory authentication & catalog state
    ├── components/
    │   ├── QueryTerminal.tsx          # SQL Worksheet, conversation flow & results
    │   ├── DatabaseExplorer.tsx       # Table metadata, schemas & snapshots
    │   ├── VirtualTable.tsx           # Virtualized data grid (AG Grid)
    │   ├── JobBuilder.tsx             # Database-to-Iceberg ETL pipeline builder
    │   ├── CSVImport.tsx              # CSV upload and staging interface
    │   ├── ConnectionPanel.tsx        # Database connector modal
    │   └── SchemaConfigurePanel.tsx   # Visual column type & watermark selector
    └── services/
        ├── api.ts                     # Catalog, database, schema, and storage APIs
        └── tasks.ts                   # Statement submission & useTaskPolling hook
```

---

## Documentation Links

* For the technical documentation index and workflow diagrams, see **[`docs/README.md`](../docs/README.md)**.
* For backend compute engine setup and abstractions, see **[`compute/README.md`](../compute/README.md)**.
* For the REST API contract, see **[`compute/openapi.yaml`](../compute/openapi.yaml)**.
