import { Component, type ReactNode } from "react";

interface Props {
  /** Names the component in the console, e.g. `plugin overlay "jarvis"`. */
  what: string;
  /** Shown in its place once it threw; nothing by default. */
  fallback?: ReactNode;
  children: ReactNode;
}

/**
 * Renders `fallback` (nothing by default) in place of a plugin's component
 * that throws, so one plugin can't take down what hosts it (the composer, the
 * Settings panel, or the whole window for an overlay). Give it a `key` that
 * changes with the component (`identityKey`) so a fixed one gets a fresh try.
 */
export class PluginBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: unknown): void {
    console.error(`Precursor: ${this.props.what} failed and was ${this.props.fallback == null ? "hidden" : "replaced"}`, error);
  }

  render(): ReactNode {
    return this.state.failed ? (this.props.fallback ?? null) : this.props.children;
  }
}
