import { Component, type ReactNode } from "react"
import { ErrorBlock } from "./states"

/** Shows an error state instead of a blank window when a screen fails to load or to render. */
export class ErrorBoundary extends Component<{ title: string; children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  render() {
    if (!this.state.error) return this.props.children
    return <ErrorBlock title={this.props.title} error={this.state.error.message} onRetry={() => window.location.reload()} className="h-full" />
  }
}
