import { defineConfig } from "vitepress";
import { withMermaid } from "vitepress-plugin-mermaid";

// Served from a dedicated custom domain (precursor.vuptime.io) at its root, so
// the base is "/". Overridable via DOCS_BASE for a different host/subpath — the
// Precursor app builds/serves the same source with DOCS_BASE=/docs/ to mount
// the docs in-app under /docs/ (see precursor/backend/main.py). GitHub Pages is
// unaffected: it keeps the default "/".
const base = process.env.DOCS_BASE || "/";

// In `precursor --dev` the docs run as a live server behind the SPA's Vite
// proxy (/docs, ws:true). Point Vite's HMR websocket at the UI origin the user
// opened so hot reloads ride through that single origin instead of the hidden
// docs port. Unset (GitHub Pages / standalone `docs:dev`) → Vite's defaults.
const hmrClientPort = process.env.PRECURSOR_DOCS_HMR_PORT
  ? Number(process.env.PRECURSOR_DOCS_HMR_PORT)
  : undefined;

export default withMermaid(
  defineConfig({
  base,
  vite: hmrClientPort ? { server: { hmr: { clientPort: hmrClientPort } } } : undefined,
  lang: "en-US",
  title: "Precursor",
  description:
    "Opinionated approach to work follow-up, built as an AI assistant — topics linked to GitHub issues, live meetings, autonomous agents, MCP, and more, in a single local-first app.",
  cleanUrls: true,
  lastUpdated: true,
  ignoreDeadLinks: true,

  head: [
    ["link", { rel: "icon", type: "image/svg+xml", href: `${base}logo.svg` }],
    ["meta", { name: "theme-color", content: "#0ea5e9" }],
    ["meta", { property: "og:type", content: "website" }],
    ["meta", { property: "og:title", content: "Precursor" }],
    [
      "meta",
      {
        property: "og:description",
        content:
          "Opinionated approach to work follow-up, built as an AI assistant — topics linked to the GitHub issues they belong to, in a single local-first app.",
      },
    ],
  ],

  themeConfig: {
    logo: "/logo.svg",

    nav: [
      { text: "Home", link: "/" },
      { text: "Guide", link: "/guide/introduction" },
      { text: "Features", link: "/features/" },
      { text: "Plugins", link: "/plugins/" },
      { text: "Reference", link: "/reference/architecture" },
      { text: "Contributing", link: "/contributing/" },
      {
        text: "GitHub",
        link: "https://github.com/lrivallain/precursor",
      },
    ],

    sidebar: {
      "/guide/": [
        {
          text: "Getting started",
          items: [
            { text: "Introduction", link: "/guide/introduction" },
            { text: "Installation", link: "/guide/installation" },
            {
              text: "Quick start",
              link: "/guide/quick-start",
              collapsed: true,
              items: [
                { text: "Agents", link: "/guide/quick-start/agents" },
                { text: "Live sessions", link: "/guide/quick-start/live-sessions" },
                { text: "Workflows", link: "/guide/quick-start/workflows" },
                { text: "Kanban", link: "/guide/quick-start/kanban" },
                { text: "Files", link: "/guide/quick-start/files" },
              ],
            },
            { text: "Configuration", link: "/guide/configuration" },
          ],
        },
        {
          text: "Explore",
          items: [
            { text: "Feature guides", link: "/features/" },
            { text: "Architecture", link: "/reference/architecture" },
            { text: "Contributing", link: "/contributing/" },
          ],
        },
      ],

      "/features/": [
        {
          text: "Feature guides",
          items: [
            { text: "Overview", link: "/features/" },
            { text: "Topics", link: "/features/topics" },
            { text: "Topic summary", link: "/features/topic-summary" },
            { text: "Collections", link: "/features/collections" },
            { text: "Chats", link: "/features/chats" },
            { text: "Live sessions", link: "/features/live-sessions" },
            { text: "Agents", link: "/features/agents-mode",
              collapsed: true,
              items: [
                { text: "Running an agent", link: "/features/agents-mode/running" },
                { text: "Orchestrating a fleet", link: "/features/agents-mode/orchestration" },
                { text: "Artifacts & state", link: "/features/agents-mode/artifacts-state" },
                { text: "Autonomous missions", link: "/features/agents-mode/missions" },
              ],
            },
            {
              text: "Workflows",
              link: "/features/workflows",
              collapsed: true,
              items: [
                { text: "Building a pipeline", link: "/features/workflows/building" },
                { text: "Configuring a step", link: "/features/workflows/steps" },
                { text: "Running a pipeline", link: "/features/workflows/running" },
                { text: "Reference", link: "/features/workflows/reference" },
                { text: "Authoring spec (for AI agents)", link: "/reference/workflow-authoring" },
              ],
            },
            { text: "Step by step", link: "/features/step-by-step" },
            { text: "Import & export", link: "/features/transfer" },
            { text: "Definition files (WIP)", link: "/features/definitions" },
            { text: "Workspaces & files", link: "/features/workspaces" },
            { text: "Canvases", link: "/features/canvas" },
            { text: "Kanban board", link: "/features/kanban" },
            { text: "Skills, roles & memory", link: "/features/skills-memory" },
            { text: "Scheduler & reminders", link: "/features/scheduler" },
            { text: "MCP (tools both ways)", link: "/features/mcp" },
            { text: "Tool approvals", link: "/features/approvals" },
            { text: "Precursor IQ", link: "/features/iq" },
            { text: "OpenAI-compatible endpoint", link: "/features/openai-endpoint" },
            { text: "Command runner", link: "/features/command-runner" },
            { text: "Attachments", link: "/features/attachments" },
            { text: "Context compression", link: "/features/context-compression" },
            { text: "Timeline & rewind", link: "/features/rewind" },
            { text: "Storage & retention", link: "/features/storage" },
            { text: "Restore a backup", link: "/features/restore" },
            { text: "Tabs", link: "/features/tabs" },
            { text: "Phone & tablet layout", link: "/features/mobile" },
            { text: "Always-on gateway (WIP)", link: "/features/gateway" },
            { text: "Keyboard shortcuts", link: "/features/keyboard-shortcuts" },
            { text: "Accessibility", link: "/features/accessibility" },
            { text: "Background app", link: "/features/background-app" },
            { text: "Quick prompt", link: "/features/quick-prompt" },
            { text: "Anonymous usage data", link: "/features/telemetry" },
            { text: "Plugins", link: "/features/plugins" },
          ],
        },
      ],

      "/reference/": [
        {
          text: "Reference",
          items: [
            { text: "Technical stack", link: "/reference/stack" },
            { text: "Architecture", link: "/reference/architecture" },
            { text: "Configuration reference", link: "/reference/configuration" },
            { text: "Models & presets", link: "/reference/models" },
            { text: "MCP reference", link: "/reference/mcp" },
            { text: "API reference", link: "/reference/api" },
            { text: "Workflow authoring spec", link: "/reference/workflow-authoring" },
            { text: "Step by step internals", link: "/reference/step-by-step" },
            { text: "Plugin reference", link: "/reference/plugins" },
          ],
        },
      ],

      "/contributing/": [
        {
          text: "Contributing",
          items: [
            { text: "Contribution guide", link: "/contributing/" },
            { text: "Development workflow", link: "/contributing/workflow" },
            { text: "Releasing", link: "/contributing/releasing" },
          ],
        },
      ],

      // The catalogue and its entries. Each entry page is generated from the
      // markdown file that *is* its catalogue record (see plugins/catalog.data.mts),
      // so this sidebar deliberately lists only the two fixed pages — a new
      // plugin doesn't need a config change to be published.
      "/plugins/": [
        {
          text: "Plugin catalogue",
          items: [
            { text: "Browse plugins", link: "/plugins/" },
            { text: "Submitting a plugin", link: "/plugins/submitting" },
          ],
        },
        {
          text: "Building one",
          items: [
            { text: "Plugins overview", link: "/features/plugins" },
            { text: "Plugin reference", link: "/reference/plugins" },
          ],
        },
      ],
    },

    socialLinks: [
      { icon: "github", link: "https://github.com/lrivallain/precursor" },
    ],

    editLink: {
      pattern:
        "https://github.com/lrivallain/precursor/edit/main/website/:path",
      text: "Edit this page on GitHub",
    },

    search: { provider: "local" },

    outline: { level: [2, 3] },

    footer: {
      message: "Released under the MIT License.",
      copyright: "Copyright © 2026 Precursor contributors",
    },
  },
  }),
);
