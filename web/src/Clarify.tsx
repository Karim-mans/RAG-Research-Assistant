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
      <input id="clarify-reply" type="text" value={reply} onChange={(e) => setReply(e.target.value)} />
      <button type="submit" disabled={sending || !reply.trim()}>Send</button>
      <button type="button" className="link" disabled={sending} onClick={() => send(null)}>Answer without it</button>
    </form>
  );
}
