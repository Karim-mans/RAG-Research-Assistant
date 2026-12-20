import { useEffect, useRef, useState } from "react";
import type { Tab } from "./tabs";

// The tabs as the bar shows them: single pages, and menus of the neighbours that share a group.
function entries(tabs: Tab[]) {
  const list: { group?: string; tabs: Tab[] }[] = [];
  for (const tab of tabs) {
    const last = list[list.length - 1];
    if (tab.group && last?.group === tab.group) last.tabs.push(tab);
    else list.push({ group: tab.group, tabs: [tab] });
  }
  return list;
}

// The navigation bar: the site name, then the tabs, some of them in menus that a button opens. On a narrow screen the
// tabs sit behind a Menu button (the stylesheet hides the list until it is open) and the menus open in place. Escape
// closes what is open, the innermost first, and puts focus back on its button.
export function SiteNav({ tabs, current }: { tabs: Tab[]; current?: Tab }) {
  const [open, setOpen] = useState(false);
  const [group, setGroup] = useState<string | null>(null);
  const menu = useRef<HTMLButtonElement>(null);
  const groupItem = useRef<HTMLLIElement>(null);

  useEffect(() => {
    if (!open && !group) return;
    const outside = (event: Event, box: HTMLElement | null | undefined) => !box?.contains(event.target as Node);
    function key(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (group) {
        groupItem.current?.querySelector("button")?.focus();
        setGroup(null);
      } else {
        menu.current?.focus();
        setOpen(false);
      }
    }
    // Tab has moved the focus by the time its key is up. Focus leaving is not enough to go by: a tap moves it before
    // the click, and on a phone closing the menu then would move the tapped item from under the finger.
    function tabbed(event: KeyboardEvent) {
      if (event.key === "Tab" && outside(event, groupItem.current)) setGroup(null);
    }
    function press(event: PointerEvent) {
      if (outside(event, groupItem.current?.closest("header"))) setGroup(null);
    }
    document.addEventListener("keydown", key);
    document.addEventListener("keyup", tabbed);
    document.addEventListener("pointerdown", press);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("keyup", tabbed);
      document.removeEventListener("pointerdown", press);
    };
  }, [open, group]);

  function close() {
    setOpen(false);
    setGroup(null);
  }
  const link = (tab: Tab) => (
    <li key={tab.path}>
      <a href={tab.path} aria-current={tab === current ? "page" : undefined} onClick={close}>{tab.label}</a>
    </li>
  );

  return (
    <header className="site-nav">
      <a className="site-name" href="/">Energy and economics research</a>
      <nav aria-label="Site">
        <button ref={menu} type="button" className="menu-button" aria-expanded={open} aria-controls="site-tabs"
                onClick={() => (open ? close() : setOpen(true))}>
          Menu
        </button>
        <ul id="site-tabs" className={open ? "open" : undefined}>
          {entries(tabs).map(({ group: name, tabs: pages }) => !name ? link(pages[0]) : (
            <li key={name} ref={group === name ? groupItem : undefined} className="nav-group">
              <button type="button" aria-expanded={group === name} aria-controls={`site-${name.toLowerCase()}`}
                      aria-current={pages.some((tab) => tab === current) || undefined}
                      onClick={() => setGroup(group === name ? null : name)}>
                {name}
              </button>
              <ul id={`site-${name.toLowerCase()}`} hidden={group !== name}>{pages.map(link)}</ul>
            </li>
          ))}
        </ul>
      </nav>
    </header>
  );
}
