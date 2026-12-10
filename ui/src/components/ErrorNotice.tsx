import type { ReactNode } from "react";
import type { ApiError } from "../api/client";
import { plain } from "../lib/text";

/** Shows a typed failure: what happened, its code, and what to do about it if anything. */
export function ErrorNotice({
  error,
  onDismiss,
  children,
}: {
  error: ApiError;
  onDismiss?: () => void;
  children?: ReactNode;
}) {
  const { code, detail, reasons, queue_position: position } = error.envelope;
  return (
    <div className="notice error" role="alert">
      <div>
        <strong>{detail}</strong>
        <code title="The service's name for this">{code}</code>
      </div>
      {reasons?.length ? (
        <ul>
          {reasons.map((reason) => (
            <li key={reason}>{plain(reason)}</li>
          ))}
        </ul>
      ) : null}
      {position ? <p>The job would be number {position} in the queue.</p> : null}
      {children}
      {onDismiss ? (
        <button className="quiet" onClick={onDismiss}>
          Dismiss
        </button>
      ) : null}
    </div>
  );
}
