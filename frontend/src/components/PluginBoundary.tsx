import { Component, type ReactNode } from "react";

/**
 * Renders nothing in place of a plugin's component that throws, so one plugin
 * can't take down what hosts it (the composer, or the whole window for an
 * overlay). `what` names it in the console, e.g. `plugin overlay "jarvis"`.
 */
export class PluginBoundary extends Component<{ what: string; children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidCatch(error: unknown): void {
    console.error(`Precursor: ${this.props.what} failed and was hidden`, error);
  }

  render(): ReactNode {
    return this.state.failed ? null : this.props.children;
  }
}
