/**
 * Extension CodeMirror pour les décorations de provenance.
 * Applique des styles visuels (fond, couleur, liseré) sans modifier le texte.
 */

import {
  Decoration,
  DecorationSet,
  EditorView,
  ViewPlugin,
  ViewUpdate,
} from "@codemirror/view";
import { RangeSetBuilder, type Extension } from "@codemirror/state";

export interface DecorationSpec {
  start: number;
  end: number;
  kind: string;
  origin: string;
  state: string;
  approximate: boolean;
}

// Classes CSS pour chaque type de décoration
export const KIND_CLASS: Record<string, string> = {
  annotation: "ambient-annotation",
  tag: "ambient-tag",
  speaker: "ambient-speaker",
  human_correction: "ambient-human",
  machine_append: "ambient-partial",
  machine_chronological: "ambient-consolidated",
  machine_upgrade: "ambient-upgrade",
  markdown_heading: "ambient-md-heading",
  markdown_bold: "ambient-md-bold",
  markdown_italic: "ambient-md-italic",
  markdown_code: "ambient-md-code",
  markdown_bullet: "ambient-md-bullet",
  markdown_numbered: "ambient-md-numbered",
  markdown_link: "ambient-md-link",
  markdown_quote: "ambient-md-quote",
};

// Labels lisibles pour la légende (#115 phase 3). Même référentiel que
// KIND_CLASS : une entrée par kind de décoration, jamais de second registre.
export const LEGEND_LABELS: Record<string, string> = {
  annotation: "Annotation manuscrite (ligne de métadonnées)",
  tag: "Tag (#projet)",
  speaker: "Locuteur (@nom : en début de ligne)",
  human_correction: "Correction humaine",
  machine_append: "Partiel machine (extrait non consolidé)",
  machine_chronological: "Consolidé machine (chronologique)",
  machine_upgrade: "Upgrade machine",
  markdown_heading: "Markdown : titre",
  markdown_bold: "Markdown : gras",
  markdown_italic: "Markdown : italique",
  markdown_code: "Markdown : code",
  markdown_bullet: "Markdown : liste à puces",
  markdown_numbered: "Markdown : liste numérotée",
  markdown_link: "Markdown : lien",
  markdown_quote: "Markdown : citation",
};

export interface LegendEntry {
  kind: string;
  label: string;
  className: string;
}

// Entrées de légende pour les kinds réellement présents dans le document.
export function legendEntries(kinds: Iterable<string>): LegendEntry[] {
  const present = new Set(kinds);
  return Object.keys(KIND_CLASS)
    .filter((kind) => present.has(kind))
    .map((kind) => ({
      kind,
      label: LEGEND_LABELS[kind] ?? kind,
      className: KIND_CLASS[kind],
    }));
}

export function buildDecorations(specs: DecorationSpec[]): DecorationSet {
  const builder = new RangeSetBuilder<Decoration>();
  const sorted = [...specs].sort((a, b) => a.start - b.start || a.end - b.end);
  for (const spec of sorted) {
    const cls = KIND_CLASS[spec.kind];
    if (!cls || spec.start >= spec.end) continue;
    const dec = Decoration.mark({
      class: cls,
      attributes: { "data-ambient-kind": spec.kind },
    });
    builder.add(spec.start, spec.end, dec);
  }
  return builder.finish();
}

// Plugin qui gère les decorations
export const decorationsPlugin = ViewPlugin.fromClass(
  class {
    decorations: DecorationSet = Decoration.none;

    constructor(_view: EditorView) {}

    update(_u: ViewUpdate) {}
  },
  {
    decorations: (v) => v.decorations,
  },
);

// Helper pour mettre à jour les decorations depuis l'API
export function setDecorations(
  view: EditorView,
  specs: DecorationSpec[],
  enabled: boolean,
) {
  const plugin = view.plugin(decorationsPlugin);
  if (!plugin) return;
  plugin.decorations = enabled ? buildDecorations(specs) : Decoration.none;
  view.dispatch({});
}

// Extension complète
export function ambientDecorations(): Extension {
  return [
    decorationsPlugin,
    EditorView.baseTheme({
      ".ambient-annotation": {
        backgroundColor: "var(--ambient-annotation-bg, #fff3cd)",
        borderLeft: "3px solid var(--ambient-annotation-border, #ffc107)",
      },
      ".ambient-tag": {
        color: "var(--ambient-tag-color, #008080)",
      },
      ".ambient-speaker": {
        fontWeight: "600",
        color: "var(--ambient-speaker-color, #6a5acd)",
      },
      ".ambient-human": {
        backgroundColor: "var(--ambient-human-bg, #d4edda)",
      },
      ".ambient-partial": {
        backgroundColor: "var(--ambient-partial-bg, #d1ecf1)",
        textDecoration: "underline dotted",
      },
      ".ambient-consolidated": {
        color: "var(--ambient-consolidated-color, #6c757d)",
      },
      ".ambient-upgrade": {
        backgroundColor: "var(--ambient-upgrade-bg, #e2e3e5)",
      },
      ".ambient-md-heading": {
        color: "var(--ambient-md-color, #6f42c1)",
        fontWeight: "700",
      },
      ".ambient-md-bold": {
        color: "var(--ambient-md-color, #6f42c1)",
        fontWeight: "600",
      },
      ".ambient-md-italic": {
        color: "var(--ambient-md-color, #6f42c1)",
        fontStyle: "italic",
      },
      ".ambient-md-code": {
        color: "var(--ambient-md-color, #6f42c1)",
        fontFamily: "monospace",
        backgroundColor: "var(--ambient-code-bg, #f8f9fa)",
      },
      ".ambient-md-bullet": {
        color: "var(--ambient-md-color, #6f42c1)",
      },
      ".ambient-md-numbered": {
        color: "var(--ambient-md-color, #6f42c1)",
      },
      ".ambient-md-link": {
        color: "var(--ambient-md-color, #6f42c1)",
        textDecoration: "underline",
      },
      ".ambient-md-quote": {
        color: "var(--ambient-md-color, #6f42c1)",
        borderLeft: "2px solid var(--ambient-md-color, #6f42c1)",
        paddingLeft: "8px",
      },
    }),
  ];
}
