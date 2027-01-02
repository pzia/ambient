// #248 : fonctions pures de synchronisation du transcript, extraites d'App.vue
// pour être testables unitairement (Unicode, rébase, conflits).

export interface Edit {
  base: number;
  oid: string;
  pos: number;
  before: string;
  insert: string;
}

export interface Change {
  from: number;
  to: number;
  insert: string;
}

/** Plus petit diff entre deux textes ; `base`/`oid` sont fournis par l'appelant. */
export function diff(a: string, b: string, base: number, oid: string): Edit {
  const x = Array.from(a),
    y = Array.from(b);
  let i = 0,
    j = 0;
  while (i < x.length && x[i] === y[i]) i++;
  while (
    j < Math.min(x.length, y.length) - i &&
    x[x.length - j - 1] === y[y.length - j - 1]
  )
    j++;
  return {
    base,
    oid,
    pos: i,
    before: x.slice(i, x.length - j).join(""),
    insert: y.slice(i, y.length - j).join(""),
  };
}

/** Changement CodeMirror minimal pour transformer `a` en `b`. */
export function minimalChange(a: string, b: string): Change {
  const x = Array.from(a),
    y = Array.from(b);
  let i = 0,
    j = 0;
  while (i < x.length && i < y.length && x[i] === y[i]) i++;
  while (
    j < Math.min(x.length, y.length) - i &&
    x[x.length - j - 1] === y[y.length - j - 1]
  )
    j++;
  return {
    from: x.slice(0, i).join("").length,
    to: x.slice(0, x.length - j).join("").length,
    insert: y.slice(i, y.length - j).join(""),
  };
}

/** Applique une édition à un texte ; lève une erreur en cas de conflit. */
export function applyText(text: string, e: Edit): string {
  const a = Array.from(text);
  if (
    e.pos > a.length ||
    a.slice(e.pos, e.pos + Array.from(e.before).length).join("") !== e.before
  )
    throw Error("conflict");
  const from = a.slice(0, e.pos).join("").length;
  return text.slice(0, from) + e.insert + text.slice(from + e.before.length);
}

/** Rebasse la position d'une édition locale après une opération distante. */
export function rebasePosition(pos: number, before: string, op: Edit): number {
  const end = pos + Array.from(before).length,
    opEnd = op.pos + Array.from(op.before).length;
  if (!before && op.before && op.pos === pos) throw Error("conflict");
  if (opEnd <= pos)
    return pos + Array.from(op.insert).length - Array.from(op.before).length;
  if (op.pos < end) throw Error("conflict");
  return pos;
}
