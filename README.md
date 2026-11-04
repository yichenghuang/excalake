# Excalake

A lightweight, local-first personal data warehouse designed to run effortlessly on your local machine, while easily extending to cloud storage and enterprise catalogs when you need them.

---

## What is Excalake?

Traditional cloud data warehouses are powerful, but they often come with high operational complexity, vendor lock-in, and unpredictable costs. On the other hand, simple local tools rarely offer features like standardized open table formats, time-travel, or structured catalog management.

**Excalake** bridges this gap. It serves as a **personal data warehouse** that runs as a single, self-contained Python process with an embedded web interface. You can spin it up on your laptop in seconds to query, transform, and manage data locally—and when your project scales, point it directly to cloud object stores or shared enterprise catalogs without rewriting your workflows.

---

## Who is it For?

### For Data Scientists & Analysts
* **Instant Local Analytics:** Explore, query, and join large datasets on your own machine without waiting on cloud provisioning or managing complex local clusters.
* **Open Formats by Default:** Work with standard Parquet and Apache Iceberg tables rather than proprietary database storage. Your data remains yours and readable by any modern tool.
* **Effortless Ingestion:** Easily pull data from existing relational databases (PostgreSQL, MySQL, Oracle, MS SQL Server) or local CSV files into governed lakehouse tables with built-in schema review.
* **Exploratory Freedom:** Run time-travel queries to inspect historical snapshots and audit how datasets evolve over time.

### For Teams & Organizations
* **Zero Infrastructure Overhead:** Give developers and data teams a lightweight, local-first environment for prototyping and data modeling before deploying to production.
* **Smooth Path to the Cloud:** Start locally with files on disk, then expand to self-hosted object storage (such as SeaweedFS, Ceph, or MinIO) or cloud storage (AWS S3) simply by updating configuration.
* **Catalog Interoperability:** Connect seamlessly to open REST catalogs like Apache Polaris to share governed datasets across teams.
* **Privacy & Control:** Keep sensitive data on your hardware or inside your private VPC with no forced telemetry or vendor dependencies.

---

## What Makes it Different?

In an era where AI enables rapid tool development, we don't claim to reinvent data science—we simply aim to provide a practical, pleasant, and accessible setup:

1. **A Complete Warehouse in One Process:** The React frontend compiles directly into static assets served by the backend engine. You run one process and get both the query engine and a full visual workspace.
2. **Local-First, Not Local-Only:** It treats your local disk as a first-class storage tier, but adheres to the exact same open lakehouse interfaces used by multi-petabyte cloud deployments.
3. **Open Standards Over Proprietary Lock-In:** By grounding data in open table and file formats, you can take your data files and use them in DuckDB, Spark, Trino, or any other ecosystem tool at any time.
4. **Gentle Learning Curve:** A clean, worksheet-oriented visual interface that makes loading data, writing queries, and tracking snapshots intuitive for newcomers and power users alike.

---

## Quick Start

### 1. Build the User Interface
The UI lives in the `control/` directory and compiles into static files served by the engine:
```bash
cd control
pnpm install
pnpm run build
cd ..
```

### 2. Launch the Application
Run the engine from the `compute/` directory with `EXCALAKE_UI=true` to enable serving the web interface:
```bash
cd compute
EXCALAKE_UI=true uv run uvicorn --app-dir src main:app --host 0.0.0.0 --port 8000
```

When the engine starts, it displays the workspace access token and an auto-unlock quick connect link:
```
======================================================
✦ EXCALAKE ACTIVE WORKSPACE ACCESS TOKEN: ✦
  xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxx

✦ QUICK CONNECT LINK (CLICK TO AUTO-UNLOCK WORKSPACE): ✦
  http://localhost:8000/?token=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx
======================================================
```

Simply click the **quick connect link** in your terminal (or enter the token at the UI prompt) to access your personal warehouse.

> **Note:** You can set a custom fixed token using the `EXCALAKE_TOKEN` environment variable (e.g., `EXCALAKE_TOKEN=my-secret-token ...`). If omitted, a fresh token is generated automatically on every startup.

---

## Project Structure

* **[`/compute`](./compute/README.md):** The core query engine, catalog coordinator, storage abstraction, and API services.
* **[`/control`](./control/README.md):** The modern, lightweight web interface and visual worksheet.
* **[`/docs`](./docs/):** Architecture designs, query flow specifications, and technical reference guides.

For deep-dive architecture details, API specifications, and configuration options, please refer to the README files within each sub-project.
