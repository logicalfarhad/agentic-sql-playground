export async function copy(text: string) {
  if (navigator.clipboard) return navigator.clipboard.writeText(text);
  // Plain http on another host: the clipboard API doesn't exist there.
  const area = document.createElement('textarea');
  area.value = text;
  document.body.append(area);
  area.select();
  const ok = document.execCommand('copy');
  area.remove();
  if (!ok) throw new Error('copy failed');
}
