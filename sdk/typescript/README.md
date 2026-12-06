# @nexus-code/sdk (TypeScript)

Dependency-free TypeScript client for the **NEXUS CODE public developer API**.
Uses the global `fetch` (Node 18+, Deno, Bun, modern browsers).

This client talks to the NEXUS API — not directly to model providers. Provider
keys stay on the server; the NEXUS API is authorised with its own bearer token.

## Install

```bash
npm install @nexus-code/sdk      # once published
# or, from this repo:
npm --prefix sdk/typescript install
npm --prefix sdk/typescript run build
```

## Usage

```ts
import { NexusClient, NexusAPIError } from "@nexus-code/sdk";

const client = new NexusClient("http://127.0.0.1:8765", { token: process.env.NEXUS_API_TOKEN });

const project = await client.createProject("Demo", { root_path: "/path/to/repo" });
const report  = await client.runTask("Add a health check endpoint", {
  run_id: "run-1",
  verify_command: "pytest -q",
});
console.log(report.summary);

// Add a provider and test it for real
await client.addProvider({ id: "openai", provider_type: "openai", api_key: "sk-..." });
console.log(await client.testProvider("openai"));
await client.refreshModels("openai");

// Stream execution events
for await (const event of client.events()) {
  console.log(event.type, event.data);
}
```

Errors carry the server code so you can branch on it:

```ts
try {
  await client.getTask("missing");
} catch (err) {
  if (err instanceof NexusAPIError && err.statusCode === 404) { /* handle */ }
}
```

## API surface

Mirrors the Python SDK and the REST endpoints in `NEXUS_PUBLIC_API.md`:
projects, sessions, providers, models, routing, generation, tasks (status +
cancel), agents, memory, usage and the SSE event stream.
