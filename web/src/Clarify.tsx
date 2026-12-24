import { useState, type FormEvent } from "react";

/** The clarifying question, asked once in place of an answer: a short reply box, or the question answered as asked. */
export function Clarify({ question, onContinue }: { question: string; onContinue: (reply: string | null) => Promise<void> }) {
  const [reply, setReply] = useState("");
  const [sending, setSending] = useState(false);

  async function send(value: string | null) {
    setSending(true);
    try {
      await onContinue(value);
    } finally {
      setSending(false);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    send(reply.trim());
  }

  return (
    <form className="clarify" onSubmit={submit}>
      <label htmlFor="clarify-reply">{question}</label>
      {/* The reply is public too, above the shared answer, so this says of it what the question's box says (MAY_BE_SHARED). */}
      <p id="clarify-shared" className="may-be-shared">
        Your reply may appear in Shared Research too. Leave out personal details.
      </p>
      <input id="clarify-reply" aria-describedby="clarify-shared" type="text" value={reply} onChange={(e) => setReply(e.target.value)} />
      <button type="submit" disabled={sending || !reply.trim()}>Send</button>
      <button type="button" className="link" disabled={sending} onClick={() => send(null)}>Answer without it</button>
    </form>
  );
}
