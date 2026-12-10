import { Component, type ReactNode } from "react";
import { asApiError } from "../api/client";
import { ErrorNotice } from "./ErrorNotice";

/** Keeps a mistake in one part of the page from taking the rest with it. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: unknown }> {
  override state: { error: unknown } = { error: null };

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  override render() {
    if (this.state.error === null) return this.props.children;
    return (
      <ErrorNotice error={asApiError(this.state.error)}>
        <button onClick={() => this.setState({ error: null })}>Try again</button>
      </ErrorNotice>
    );
  }
}
