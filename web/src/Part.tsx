// A guard round each part of a page. React takes the whole page down, the menu and the question box included, when
// anything on it cannot be drawn: one empty value in one data file is enough.
import { Component, type ReactNode } from "react";

type Props = {
  children: ReactNode;
  /** What cannot be shown, at the start of the sentence that says so. */
  name?: string;
  /** Stands in the part's place instead of that sentence. */
  fallback?: ReactNode;
};

/** One part of a page. When it cannot be drawn, its place says so and the rest of the page stays. It guards the components
 * inside it, not what is worked out where it stands: data has to be read by a component within, or through `attempt`. */
export class Part extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  // The page was drawn again, perhaps from newer data or for another choice of the visitor's, so the part is tried again.
  componentDidUpdate(before: Props) {
    if (this.state.failed && before.children !== this.props.children) this.setState({ failed: false });
  }

  render() {
    const { children, name = "This part", fallback } = this.props;
    if (!this.state.failed) return children;
    return fallback ?? <p role="alert">{cannotShow(name)}</p>;
  }
}

export const cannotShow = (name: string) => `${name} cannot be shown at the moment. Please try again later.`;

/** What `work` gives, or null when a damaged file stops it: for what a page itself works out from a file. */
export function attempt<T>(work: () => T): T | null {
  try {
    return work();
  } catch (error) {
    console.error(error);
    return null;
  }
}
