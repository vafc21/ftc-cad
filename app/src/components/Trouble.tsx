import { useEffect, useState } from "react";
import type { WorkspaceState } from "../state/workspace";
import { FailedIcon } from "./FailedIcon";

interface Props {
  connection: "off" | "no_tailscale";
  /** See `WorkspaceState`. */
  nextTry: WorkspaceState["nextTry"];
  /** A job of the open project is not over. */
  isRunning: boolean;
  isKeyUnchecked: boolean;
  onTryNow: () => void;
}

/** Why the server can't be reached, where the user looks: at the top of the block. */
export function Trouble({ connection, nextTry, isRunning, isKeyUnchecked, onTryNow }: Props) {
  const isOff = connection === "off";
  return (
    <>
      <div className="trouble line">
        <FailedIcon />
        <p>
          <span role="status">
            {isOff ? (
              <strong>Can't reach the server.</strong>
            ) : (
              <>
                <strong>Not connected.</strong> Turn on Tailscale on this laptop.
              </>
            )}
          </span>
          {/* Outside of the status, or each second would be read out. */}
          {isOff && (
            <>
              {" "}
              <Countdown nextTry={nextTry} />
            </>
          )}
        </p>
        {isOff && (
          <button type="button" onClick={onTryNow}>
            Try now
          </button>
        )}
      </div>
      {isRunning && (
        <p>
          {isOff
            ? "If the server is still running, the job goes on and waits up to 30 min for this laptop."
            : "The job goes on on the server and waits up to 30 min for this laptop."}
        </p>
      )}
      {isKeyUnchecked && <p className="quiet">The key isn't checked yet.</p>}
    </>
  );
}

function Countdown({ nextTry }: { nextTry: number | null }) {
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    if (nextTry === null) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 250);
    return () => clearInterval(timer);
  }, [nextTry]);
  const seconds = nextTry === null ? 0 : Math.ceil((nextTry - now) / 1000);
  return <span className="countdown quiet">{seconds > 0 ? `Trying again in ${seconds} s.` : "Trying again now."}</span>;
}
