import type { ReactNode } from "react";
import "./ledger.css";

type Props = { title: string; intro: string; children: ReactNode };

export function RecordPage({ title, intro, children }: Props) {
  return (
    <main className="ledger record">
      <header className="band">
        <div>
          <h1>{title}</h1>
          <p>{intro}</p>
        </div>
      </header>
      <div className="record-body">{children}</div>
    </main>
  );
}
