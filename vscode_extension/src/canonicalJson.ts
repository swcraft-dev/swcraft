// The JSON text Python's `json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True)` writes,
// plus a final newline: the one writer of the links store's approvals file's text (linkingCore.ts).
// Pure, no import.

/** Python's `str` order: by code point, which `Array.prototype.sort` (UTF-16 units) is not. */
export function codePointOrder(left: string, right: string): number {
  const a = [...left];
  const b = [...right];
  for (let i = 0; i < Math.min(a.length, b.length); i += 1) {
    const difference = (a[i].codePointAt(0) ?? 0) - (b[i].codePointAt(0) ?? 0);
    if (difference !== 0) {
      return difference;
    }
  }
  return a.length - b.length;
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function serializeValue(value: unknown, indent: string): string {
  if (Array.isArray(value)) {
    if (value.length === 0) {
      return "[]";
    }
    const inner = `${indent}  `;
    return `[\n${value.map((item) => inner + serializeValue(item, inner)).join(",\n")}\n${indent}]`;
  }
  if (isObject(value)) {
    const keys = Object.keys(value)
      .filter((key) => value[key] !== undefined)
      .sort(codePointOrder);
    if (keys.length === 0) {
      return "{}";
    }
    const inner = `${indent}  `;
    const members = keys.map(
      (key) => `${inner}${JSON.stringify(key)}: ${serializeValue(value[key], inner)}`,
    );
    return `{\n${members.join(",\n")}\n${indent}}`;
  }
  return JSON.stringify(value);
}

/**
 * *value*'s canonical text and a final newline: keys sorted by code point at every depth, a member
 * whose value is `undefined` left out, two-space indentation, separators `","` and `": "`,
 * non-ASCII kept. Objects are written member by member: `JSON.stringify` would put an integer-like
 * key first whatever the order.
 */
export function canonicalJsonText(value: unknown): string {
  return `${serializeValue(value, "")}\n`;
}
