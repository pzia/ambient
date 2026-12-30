export function createCapabilities(apiCatalog) {
  const operations = Array.isArray(apiCatalog?.operations) ? apiCatalog.operations : [];
  const keys = new Set(operations.map((operation) => `${String(operation.method || '').toUpperCase()} ${operation.path}`));
  return Object.freeze({
    has(method, path) {
      return keys.has(`${String(method || '').toUpperCase()} ${path}`);
    },
    count: operations.length,
    keys,
  });
}
