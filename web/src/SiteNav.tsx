import { useRef, useState, type KeyboardEvent } from "react";
import type { Tab } from "./tabs";

// The navigation bar: the site name, then the tabs. On a narrow screen the tabs sit behind a Menu button (the
// stylesheet hides the list until it is open); Escape closes it and puts focus back on the button.
export function SiteNav({ tabs, current }: { tabs: Tab[]; current?: Tab }) {
  const [open, setOpen] = useState(false);
  const menu = useRef<HTMLButtonElement>(null);

  function closeOnEscape(event: KeyboardEvent) {
    if (event.key !== "Escape" || !open) return;
    setOpen(false);
    menu.current?.focus();
  }

  return (
    <header className="site-nav" onKeyDown={closeOnEscape}>
      <a className="site-name" href="/">Energy and economics research</a>
      <nav aria-label="Site">
        <button ref={menu} type="button" className="menu-button" aria-expanded={open} aria-controls="site-tabs"
                onClick={() => setOpen(!open)}>
          Menu
        </button>
        <ul id="site-tabs" className={open ? "open" : undefined}>
          {tabs.map((tab) => (
            <li key={tab.path}>
              <a href={tab.path} aria-current={tab === current ? "page" : undefined} onClick={() => setOpen(false)}>
                {tab.label}
              </a>
            </li>
          ))}
        </ul>
      </nav>
    </header>
  );
}
