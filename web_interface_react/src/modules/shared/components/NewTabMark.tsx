/** True for an absolute http(s) address on another host than this app; a path (`/ner/1`) is a Lenie page. */
export const isExternalHref = (href: string): boolean => {
  if (!/^https?:\/\//i.test(href)) return false;
  try {
    return new URL(href).host !== window.location.host;
  } catch {
    return false;
  }
};

/**
 * Arrow after a link that opens in a new tab, hidden from screen readers so it does not change the link's name.
 * "↗" = an external site, "⧉" = another Lenie page in a new tab. Pass the link's own address (`to` / `href`).
 */
export const NewTabMark = ({ to }: { to: string }) => {
  const external = isExternalHref(to);
  return (
    <span aria-hidden="true" data-new-tab={external ? "external" : "lenie"}
      title={external ? "Otwiera zewnętrzną stronę w nowej karcie" : "Otwiera stronę Lenie w nowej karcie"}> {external ? "↗" : "⧉"}</span>
  );
};
