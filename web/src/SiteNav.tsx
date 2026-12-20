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
  const [openGroup, setOpenGroup] = useState<string | null>(null);
  const menuButton = useRef<HTMLButtonElement>(null);
  const groupItem = useRef<HTMLLIElement>(null);

  useEffect(() => {
    if (!open && !openGroup) return;
    const outside = (event: Event, box: HTMLElement | null | undefined) => !box?.contains(event.target as Node);
    function key(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      if (openGroup) {
        groupItem.current?.querySelector("button")?.focus();
        setOpenGroup(null);
      } else {
        menuButton.current?.focus();
        setOpen(false);
      }
    }
    // Tab has moved the focus by the time its key is up. Focus leaving is not enough to go by: a tap moves it before
    // the click, and on a phone closing the menu then would move the tapped item from under the finger.
    function tabbed(event: KeyboardEvent) {
      if (event.key === "Tab" && outside(event, groupItem.current)) setOpenGroup(null);
    }
    // For the same reason a press inside the phone's open list leaves the menu to the click.
    function press(event: PointerEvent) {
      if (outside(event, open ? groupItem.current?.closest("header") : groupItem.current)) setOpenGroup(null);
    }
    document.addEventListener("keydown", key);
    document.addEventListener("keyup", tabbed);
    document.addEventListener("pointerdown", press);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("keyup", tabbed);
      document.removeEventListener("pointerdown", press);
    };
  }, [open, openGroup]);

  function close() {
    setOpen(false);
    setOpenGroup(null);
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
        <button ref={menuButton} type="button" className="menu-button" aria-expanded={open} aria-controls="site-tabs"
                onClick={() => (open ? close() : setOpen(true))}>
          Menu
        </button>
        <ul id="site-tabs" className={open ? "open" : undefined}>
          {entries(tabs).map(({ group: name, tabs: pages }) => !name ? link(pages[0]) : (
            <li key={name} ref={openGroup === name ? groupItem : undefined} className="nav-group">
              <button type="button" aria-expanded={openGroup === name} aria-controls={`site-${name.toLowerCase()}`}
                      aria-current={pages.some((tab) => tab === current) || undefined}
                      onClick={() => setOpenGroup(openGroup === name ? null : name)}>
                {name}
              </button>
              <ul id={`site-${name.toLowerCase()}`} hidden={openGroup !== name}>{pages.map(link)}</ul>
            </li>
          ))}
        </ul>
      </nav>
    </header>
  );
}
