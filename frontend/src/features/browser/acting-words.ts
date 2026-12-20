/** What the pane says Row-Bot is doing: "Clicking button "Next"" reads as "Clicking "Next"". */
export function actingWords(acting: string) {
  return acting.replace(
    /^(\w+ing(?: into)?) (?:button|link|textbox|searchbox|radio|checkbox|combobox|option|tab|menuitem|switch|control) /,
    '$1 ',
  );
}
