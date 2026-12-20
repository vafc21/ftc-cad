import { useEffect, useLayoutEffect, useRef } from "react";
import { count, minutes } from "../lib/format";
import type { FailureText } from "../lib/failure";
import { type Helper, type Job, type SessionState, type Step, isFinal } from "../state/session";
import { FailedIcon } from "./FailedIcon";
import { Icon, PlateSketch } from "./Icons";

/** What was asked and answered. What the user acts on is in the block below it. */
export function Chat({
  session: { earlier, job, isSending, proposal, undone },
  onBringBack,
  failure,
}: {
  session: SessionState;
  onBringBack: () => void;
  /** How a failed job reads. */
  failure: (job: Job) => FailureText;
}) {
  const canBringBack = !!job && undone?.jobId === job.id && !isSending;
  const chat = useFollow(job?.id);
  return (
    <div className="chat" role="log" aria-label="Chat" tabIndex={0} ref={chat}>
      {!job && (
        <div className="intro">
          <PlateSketch />
          <p><strong>Describe a part or a change.</strong> For example: "Make a 60 x 40 x 6 mm plate with two 5 mm holes 40 mm apart".</p>
        </div>
      )}
      {earlier.map((job) => (
        <ChatJob key={job.id} job={job} isOver failure={failure} />
      ))}
      {/* Its end is in the block as long as something can be done about it. */}
      {job && (
        <ChatJob
          key={job.id}
          job={job}
          isOver={isSending || (!proposal && job.state !== "failed")}
          onBringBack={canBringBack ? onBringBack : undefined}
          failure={failure}
        />
      )}
    </div>
  );
}

interface ChatJobProps {
  job: Job;
  isOver: boolean;
  onBringBack?: () => void;
  failure: (job: Job) => FailureText;
}

function ChatJob({ job, isOver, onBringBack, failure }: ChatJobProps) {
  const { message, text, state, steps, helpers } = job;
  const hasEnded = isFinal(state);
  const worked = hasEnded ? workedText(job) : null;
  return (
    <section className="job">
      {message !== undefined && <p className="mine">{message}</p>}
      {worked && steps.length === 0 && <p className="quiet">{worked}</p>}
      {worked && steps.length > 0 && (
        <details className="worked">
          <summary><Icon name="steps" size={15} />{worked}<Icon name="next" size={13} /></summary>
          <Steps steps={steps} />
        </details>
      )}
      {/* Their text is their own: it stays in here, never in the answer. */}
      {helpers.length > 0 && (
        <details className="worked helpers">
          <summary><Icon name="team" size={15} />Used {count(helpers.length, "helper")}<Icon name="next" size={13} /></summary>
          <ol>
            {helpers.map((helper) => (
              <HelperLines key={helper.number} helper={helper} isWorking={!hasEnded && helper.state === "working"} />
            ))}
          </ol>
        </details>
      )}
      {text && <p className="answer">{text}</p>}
      {!hasEnded && <Steps steps={steps} isWorking={state === "running"} />}
      {hasEnded && isOver && state !== "failed" && (
        <p className="quiet end">
          <Icon name={job.settled === "undone" ? "undo" : state === "stopped" ? "stop" : "check"} />
          {endText(job)}
          {onBringBack && (
            <button type="button" onClick={onBringBack}>
              Bring it back
            </button>
          )}
        </p>
      )}
      {hasEnded && isOver && state === "failed" && (
        <div className="failure">
          <FailedIcon />
          <p>
            <strong>{failure(job).lead}</strong> {failure(job).text}
          </p>
        </div>
      )}
    </section>
  );
}

function Steps({ steps, isWorking = false }: { steps: Step[]; isWorking?: boolean }) {
  if (steps.length === 0 && !isWorking) return null;
  return (
    <ul className="steps">
      {steps.map((step) => (
        <li key={step.callId}>{stepText(step)}</li>
      ))}
      {isWorking && (
        <li className="now" key="now">
          Working on the next step
        </li>
      )}
    </ul>
  );
}

function HelperLines({ helper: { number, task, tools, text }, isWorking }: { helper: Helper; isWorking: boolean }) {
  // On one line, whatever line breaks the AI wrote into it.
  const oneLine = task.replace(/\s+/g, " ").trim();
  return (
    <li>
      <p className="task">{oneLine || `Helper ${number}`}</p>
      {(tools.length > 0 || isWorking) && (
        <ul className="steps">
          {tools.map((tool, i) => (
            <li key={i}>{helperToolText(tool)}</li>
          ))}
          {isWorking && <li className="now">Still working</li>}
        </ul>
      )}
      {text && <p className="said">{text}</p>}
    </li>
  );
}

const HELPER_TOOLS: Record<string, string> = {
  read_design: "Read the design",
  write_design: "Worked on the design", // no result is sent, so it may not have changed it
  run_design: "Ran the design",
  take_pictures: "Took pictures of it",
};

const helperToolText = (tool: string) =>
  Object.hasOwn(HELPER_TOOLS, tool) ? HELPER_TOOLS[tool] : "Did a step this app doesn't know";

function stepText({ tool, isOk, pictures }: Step): string {
  if (tool === "take_pictures") return isOk ? `Took ${count(pictures, "picture")} of it` : "Could not take pictures of it";
  if (tool === "run_design") return isOk ? "Ran the design: no errors" : "Ran the design: it had an error";
  return "Could not do a step this app doesn't know"; // a newer server's, answered as unknown

}

/** Only what the app knows, see `isWhole`. */
function workedText({ isWhole, startedAt, endedAt, steps }: Job): string | null {
  if (!isWhole) return steps.length > 0 ? "Worked" : null;
  const hasTimes = startedAt !== undefined && endedAt !== undefined;
  const time = hasTimes ? (minutes(endedAt - startedAt) ?? (steps.length > 0 ? "under 1 min" : null)) : null;
  if (!time && steps.length === 0) return null;
  return [time ? `Worked ${time}` : "Worked", steps.length > 0 && count(steps.length, "step")].filter(Boolean).join(", ");
}

function endText({ state, settled, keptAs, undoneTo, madeOn, endedOn }: Job): string {
  if (settled === "kept") return `Kept as version ${keptAs}`;
  if (settled === "undone" && undoneTo !== undefined) {
    return undoneTo === madeOn ? `Undone. Back to version ${undoneTo}.` : `Undone. Now on version ${undoneTo}.`;
  }
  if (settled === "undone") return "Undone";
  if (state !== "stopped") return "Done";
  return endedOn === undefined ? "Stopped. Nothing was changed." : `Stopped. Nothing was changed, still version ${endedOn}.`;
}

type Mode = "answer" | "end" | "off";

/**
 * Scrolls along with what is new. An answer that is longer than the chat stays at its first line, since
 * it is read from there. Whoever scrolls elsewhere is left alone, until the next job. Whoever opens a
 * folded line to read it is left alone until it is closed again: then the chat goes on as before.
 */
function useFollow(jobId: string | undefined) {
  const chat = useRef<HTMLDivElement>(null);
  const mode = useRef<Mode>("answer");
  /** Where this put the chat last. */
  const place = useRef(0);
  /** The folded lines that are open, and the mode from before the first of them was opened. */
  const folds = useRef({ open: new Set<Element>(), before: null as Mode | null });

  const follow = () => {
    const log = chat.current;
    if (!log || mode.current === "off") return;
    let target = log.scrollHeight - log.clientHeight;
    if (mode.current === "answer") {
      const answers = log.querySelectorAll<HTMLElement>(".job:last-child .answer");
      const top = answers[0] && answers[0].getBoundingClientRect().top - log.getBoundingClientRect().top;
      if (top !== undefined) target = Math.min(target, log.scrollTop + top - 8);
    }
    log.scrollTop = target;
    place.current = log.scrollTop;
  };

  useLayoutEffect(() => {
    mode.current = "answer";
    folds.current = { open: new Set(), before: null };
  }, [jobId]);
  useLayoutEffect(follow); // after every change

  useEffect(() => {
    const log = chat.current!;
    const size = new ResizeObserver(follow); // the block below grows and shrinks
    size.observe(log);
    const scrolled = () => {
      if (Math.abs(log.scrollTop - place.current) < 2) return;
      mode.current = log.scrollHeight - log.clientHeight - log.scrollTop < 2 ? "end" : "off";
    };
    // It does not bubble.
    const toggled = (event: Event) => {
      const fold = event.target as HTMLDetailsElement;
      const { open } = folds.current;
      if (fold.open) {
        if (open.size === 0) folds.current.before = mode.current;
        open.add(fold);
        mode.current = "off";
      } else if (open.delete(fold) && open.size === 0 && folds.current.before !== null) {
        mode.current = folds.current.before;
        folds.current.before = null;
        follow();
      }
    };
    log.addEventListener("scroll", scrolled);
    log.addEventListener("toggle", toggled, true);
    return () => {
      size.disconnect();
      log.removeEventListener("scroll", scrolled);
      log.removeEventListener("toggle", toggled, true);
    };
  }, []);

  return chat;
}
