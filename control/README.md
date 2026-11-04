# excalake Control Dashboard

The React + TypeScript frontend dashboard for the **excalake** data platform, built with Vite and designed with volatile, in-memory credential safety.

## Getting Started

This project uses **Volta** to pin the development environment runtime. It ensures that the exact Node.js and npm versions are automatically activated for consistency across machines.

### Prerequisites

Ensure you have [Volta](https://volta.sh/) installed:
```bash
curl https://get.volta.sh | bash
```

### Installation

1. Navigate to the `control` directory:
   ```bash
   cd control
   ```

2. Install dependencies:
   ```bash
   npm install
   ```

### Running the Development Server

Start the development server with Vite:
```bash
npm run dev
```

The application will be accessible at [http://localhost:3000](http://localhost:3000).

Vite is configured to proxy API requests under `/v1` to the backend compute layer at `http://localhost:8000` automatically.

### Building for Production

Compile and bundle the application into static assets:
```bash
npm run build
```

Verify the production build locally:
```bash
npm run preview
```

---

## Directory Structure
```
control/
├── package.json             # Volta pins (Node.js 22, npm 10) & scripts
├── tsconfig.json            # TypeScript bundler configuration
├── vite.config.ts           # Vite server, port, and proxy configuration
├── index.html               # App mount page
└── src/
    ├── main.tsx             # Application bootstrap & Context provider injection
    ├── App.tsx              # Main entry layout
    ├── context/
    │   └── DatabaseSessionContext.tsx  # In-memory volatile credential state
    ├── components/
    │   └── JobBuilder.tsx   # Polished pipeline form layout & UI logic
    └── services/
        └── api.ts           # Polymorphic payload mapper & API fetch service
```
