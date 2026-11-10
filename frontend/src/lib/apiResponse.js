const WRAPPER_KEYS = ["data", "result", "payload", "response", "report", "dashboard"];
const LIST_KEYS = [
  "items",
  "results",
  "rows",
  "records",
  "list",
  "plans",
  "clients",
  "businesses",
  "categories",
  "notifications",
  "ads",
  "requests",
  "tracks",
  "users",
];

export function unwrapApiPayload(payload, maxDepth = 6) {
  let current = payload;
  for (let depth = 0; depth < maxDepth; depth += 1) {
    if (!current || typeof current !== "object" || Array.isArray(current)) return current;
    let nested;
    for (const key of WRAPPER_KEYS) {
      const value = current[key];
      if (value && typeof value === "object") {
        nested = value;
        break;
      }
    }
    if (!nested) return current;
    current = nested;
  }
  return current;
}

function keyedCollection(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const keys = Object.keys(value);
  if (keys.some((key) => WRAPPER_KEYS.includes(key) || LIST_KEYS.includes(key))) return null;
  const values = Object.values(value);
  if (values.length === 0) return [];
  return values.every((item) =>
    Array.isArray(item) || (item && typeof item === "object" && !Array.isArray(item))
  ) ? values : null;
}

function collectionValue(value) {
  if (Array.isArray(value)) return value;
  return keyedCollection(value);
}

export function extractApiList(payload, preferredKeys = [], allowGenericFallback = true) {
  const keys = [...new Set([...preferredKeys, ...LIST_KEYS, ...WRAPPER_KEYS])];
  const visited = new Set();

  const visit = (value, depth) => {
    if (Array.isArray(value)) return value;
    if (!value || typeof value !== "object" || depth > 6 || visited.has(value)) return null;
    visited.add(value);

    for (const key of keys) {
      const collection = collectionValue(value[key]);
      if (collection !== null) return collection;
    }
    for (const key of keys) {
      const nested = visit(value[key], depth + 1);
      if (nested !== null) return nested;
    }
    return null;
  };

  const preferred = preferredKeys.length
    ? visitPreferred(payload, preferredKeys, 0, new Set())
    : null;
  return preferred !== null ? preferred : (allowGenericFallback ? visit(payload, 0) : null) || [];
}

function visitPreferred(value, preferredKeys, depth, visited) {
  if (Array.isArray(value)) return null;
  if (!value || typeof value !== "object" || depth > 6 || visited.has(value)) return null;
  visited.add(value);
  for (const key of preferredKeys) {
    const collection = collectionValue(value[key]);
    if (collection !== null) return collection;
  }
  for (const key of WRAPPER_KEYS) {
    const found = visitPreferred(value[key], preferredKeys, depth + 1, visited);
    if (found !== null) return found;
  }
  return null;
}

export function hasApiList(payload, preferredKeys = []) {
  if (Array.isArray(payload)) return true;
  if (!payload || typeof payload !== "object") return false;
  for (const key of preferredKeys) {
    if (collectionValue(payload[key]) !== null) return true;
  }
  for (const key of WRAPPER_KEYS) {
    if (hasApiList(payload[key], preferredKeys)) return true;
  }
  return false;
}

export function normalizeReportPayload(payload) {
  const source = unwrapApiPayload(payload);
  const columnsPayload = extractApiList(source, ["columns", "headers", "fields"], false);
  const rawRows = extractApiList(source, ["rows", "records", "items", "results"]);
  const columns = columnsPayload.map((column) => {
    if (typeof column === "string") return column;
    if (column && typeof column === "object") {
      return column.label || column.title || column.name || column.key || "Coluna";
    }
    return String(column ?? "");
  });

  const validRows = rawRows
    .filter((row) => Array.isArray(row) || (row && typeof row === "object"))
    .map((row) => {
      if (Array.isArray(row)) return row;
      const keys = Object.keys(row);
      const resolvedColumns = columns.length ? columns : keys;
      return resolvedColumns.map((column, index) => {
        const key = typeof column === "string"
          ? column
          : column?.key || column?.name || column?.title || String(index);
        return row[key] ?? row[key.toLowerCase()] ?? "";
      });
    });

  const finalColumns = columns.length
    ? columns
    : validRows.length && Array.isArray(validRows[0])
      ? validRows[0].map((_, index) => `Coluna ${index + 1}`)
      : [];

  return {
    columns: finalColumns,
    rows: validRows.map((row) => Array.isArray(row) ? row : []),
  };
}
