export function normalizeBackendOrigin(value) {
  if (typeof value !== "string") return "";
  return value.trim().replace(/\/+$/, "");
}

export function buildApiBaseUrl(value) {
  return `${normalizeBackendOrigin(value)}/api`;
}

export function buildMediaUrl(value, path) {
  if (!path) return null;
  if (/^https?:\/\//i.test(path)) return path;
  const origin = normalizeBackendOrigin(value);
  return `${origin}${path.startsWith("/") ? path : `/${path}`}`;
}

export function buildFileUrl(value, id) {
  if (!id) return null;
  const origin = normalizeBackendOrigin(value);
  return `${origin}/api/media/${id}`;
}
