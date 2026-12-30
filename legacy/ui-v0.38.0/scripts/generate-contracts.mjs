import fs from "node:fs";
import path from "node:path";
import { GENERATED, ROOT, readJson } from "./lib/project.mjs";

const openapiPath = path.join(ROOT, "contracts", "current", "openapi.json");
const outputDir = GENERATED;
const spec = readJson(openapiPath);
fs.mkdirSync(outputDir, { recursive: true });

const HTTP_METHODS = ["get", "post", "put", "patch", "delete"];

const expectedPaths = [
  "/api/v1/health",
  "/api/v1/sessions",
  "/api/v1/sessions/{session_id}",
  "/api/v1/sessions/{session_id}/transcript",
  "/api/v1/sessions/{session_id}/speakers",
  "/api/v1/sessions/{session_id}/speaker-matches",
  "/api/v1/speakers",
  "/api/v1/speakers/{profile_id}",
  "/api/v1/speakers/{profile_id}/samples",
  "/api/v1/speaker-duplicate-candidates",
  "/api/v1/search",
  "/api/v1/events",
  "/api/v1/control/pause",
  "/api/v1/control/resume",
  "/api/v1/sessions/{session_id}/attachments",
  "/api/v1/session-attachments/{attachment_id}",
  "/api/v1/sessions/{session_id}/speaker-identity-suggestions",
  "/api/v1/sessions/{session_id}/documents",
  "/api/v1/session-documents/{document_id}",
  "/api/v1/batch/status",
  "/api/v1/batch/enqueue",
  "/api/v1/sessions/{session_id}/batch-transcriptions",
  "/api/v1/batch-transcriptions/{batch_id}",
  "/api/v1/session-documents/{document_id}/download"
];
for (const endpoint of expectedPaths) {
  if (!spec.paths?.[endpoint]) throw new Error(`Contrat incomplet: endpoint absent ${endpoint}`);
}

function refValue(ref) {
  if (!ref?.startsWith("#/")) return null;
  return ref.slice(2).split("/").reduce((value, part) => value?.[part.replaceAll("~1", "/").replaceAll("~0", "~")], spec);
}

function resolveSchema(schema, stack = new Set()) {
  if (!schema || typeof schema !== "object") return schema;
  if (schema.$ref) {
    if (stack.has(schema.$ref)) return { $ref: schema.$ref };
    const target = refValue(schema.$ref);
    if (!target) return { $ref: schema.$ref };
    const next = new Set(stack); next.add(schema.$ref);
    return resolveSchema(target, next);
  }
  if (schema.allOf) return { ...schema, allOf: schema.allOf.map(s => resolveSchema(s, stack)) };
  if (schema.oneOf) return { ...schema, oneOf: schema.oneOf.map(s => resolveSchema(s, stack)) };
  if (schema.anyOf) return { ...schema, anyOf: schema.anyOf.map(s => resolveSchema(s, stack)) };
  const out = { ...schema };
  if (schema.items) out.items = resolveSchema(schema.items, stack);
  if (schema.properties) out.properties = Object.fromEntries(Object.entries(schema.properties).map(([k, v]) => [k, resolveSchema(v, stack)]));
  if (schema.additionalProperties && schema.additionalProperties !== true) out.additionalProperties = resolveSchema(schema.additionalProperties, stack);
  return out;
}

function resolveParameter(parameter) {
  if (!parameter) return parameter;
  if (parameter.$ref) return resolveParameter(refValue(parameter.$ref));
  return { ...parameter, schema: resolveSchema(parameter.schema) };
}

function safeName(name) { return name.replace(/[^A-Za-z0-9_$]/g, "_"); }
function tsType(schema, stack = new Set()) {
  if (!schema) return "unknown";
  if (schema.$ref) return safeName(schema.$ref.split("/").at(-1));
  if (schema.oneOf) return schema.oneOf.map(s => tsType(s, stack)).join(" | ");
  if (schema.allOf) return schema.allOf.map(s => tsType(s, stack)).join(" & ");
  if (Array.isArray(schema.type)) return schema.type.map(t => tsType({ ...schema, type: t }, stack)).join(" | ");
  if (schema.enum) return schema.enum.map(v => JSON.stringify(v)).join(" | ");
  if (schema.type === "string") return "string";
  if (schema.type === "integer" || schema.type === "number") return "number";
  if (schema.type === "boolean") return "boolean";
  if (schema.type === "null") return "null";
  if (schema.type === "array") return `Array<${tsType(schema.items, stack)}>`;
  if (schema.type === "object" || schema.properties || schema.additionalProperties) {
    const required = new Set(schema.required || []);
    const fields = Object.entries(schema.properties || {}).map(([k, v]) => `${JSON.stringify(k)}${required.has(k) ? "" : "?"}: ${tsType(v, stack)};`);
    if (schema.additionalProperties) fields.push(`[key: string]: ${schema.additionalProperties === true ? "unknown" : tsType(schema.additionalProperties, stack)};`);
    return `{ ${fields.join(" ")} }`;
  }
  return "unknown";
}

function sampleForSchema(schema, depth = 0) {
  schema = resolveSchema(schema);
  if (!schema || depth > 5) return null;
  if (schema.example !== undefined) return schema.example;
  if (schema.default !== undefined) return schema.default;
  if (schema.enum?.length) return schema.enum[0];
  if (schema.oneOf?.length) return sampleForSchema(schema.oneOf[0], depth + 1);
  if (schema.anyOf?.length) return sampleForSchema(schema.anyOf[0], depth + 1);
  if (schema.allOf?.length) {
    const parts = schema.allOf.map(s => sampleForSchema(s, depth + 1)).filter(v => v && typeof v === "object" && !Array.isArray(v));
    if (parts.length) return Object.assign({}, ...parts);
  }
  if (schema.type === "boolean") return false;
  if (schema.type === "integer" || schema.type === "number") return schema.minimum ?? 1;
  if (schema.type === "array") return [];
  if (schema.type === "object" || schema.properties) {
    const required = new Set(schema.required || []);
    const out = {};
    for (const [name, property] of Object.entries(schema.properties || {})) {
      if (required.has(name) || property.default !== undefined || property.example !== undefined) out[name] = sampleForSchema(property, depth + 1);
    }
    return out;
  }
  if (schema.type === "string") {
    if (schema.format === "date-time") return new Date(0).toISOString();
    return "";
  }
  return null;
}

function primaryTagFor(route, operation) {
  if (operation.tags?.[0]) return operation.tags[0];
  if (route.includes("/stt/")) return "STT";
  if (route === "/api/v1/metrics") return "System";
  if (route.includes("speaker-operation")) return "Speakers";
  return "Other";
}

let declarations = `/** AUTO-GÉNÉRÉ depuis contracts/current/openapi.json. Ne pas éditer. */\n`;
declarations += `export const API_CONTRACT_VERSION: ${JSON.stringify(spec.info?.version || "unknown")};\n\n`;
for (const [name, schema] of Object.entries(spec.components?.schemas || {})) {
  declarations += `export type ${safeName(name)} = ${tsType(schema)};\n\n`;
}
fs.writeFileSync(path.join(outputDir, "ambient-api.d.ts"), declarations);

const operations = {};
const catalog = [];
for (const [route, item] of Object.entries(spec.paths || {})) {
  for (const method of HTTP_METHODS) {
    const operation = item[method];
    if (!operation) continue;
    const id = operation.operationId || `${method}_${route}`;
    operations[id] = { method: method.toUpperCase(), path: route };
    const parameters = [...(item.parameters || []), ...(operation.parameters || [])].map(resolveParameter).filter(Boolean);
    const jsonBody = operation.requestBody?.content?.["application/json"];
    const responseCatalog = Object.entries(operation.responses || {}).map(([status, response]) => {
      const resolvedResponse = response?.$ref ? refValue(response.$ref) : response;
      return {
        status,
        description: resolvedResponse?.description || "",
        content_types: Object.keys(resolvedResponse?.content || {}),
      };
    });
    const primaryTag = primaryTagFor(route, operation);
    catalog.push({
      id,
      key: `${method.toUpperCase()} ${route}`,
      method: method.toUpperCase(),
      path: route,
      summary: operation.summary || id,
      description: operation.description || "",
      tag: primaryTag,
      parameters: parameters.map(parameter => ({
        name: parameter.name,
        in: parameter.in,
        required: Boolean(parameter.required),
        description: parameter.description || "",
        schema: parameter.schema || {},
      })),
      request_body: jsonBody ? {
        required: Boolean(operation.requestBody?.required),
        schema: resolveSchema(jsonBody.schema),
        sample: sampleForSchema(jsonBody.schema),
      } : null,
      responses: responseCatalog,
      event_stream: route === "/api/v1/events",
      media_response: route === "/api/v1/audio-previews/{preview_id}/media",
    });
  }
}

const meta = {
  generated_from: "contracts/current/openapi.json",
  api_contract_version: spec.info?.version,
  operations
};
fs.writeFileSync(path.join(outputDir, "contract-meta.json"), `${JSON.stringify(meta, null, 2)}\n`);
fs.writeFileSync(path.join(outputDir, "api-catalog.json"), `${JSON.stringify({ api_contract_version: spec.info?.version, operations: catalog }, null, 2)}\n`);
fs.writeFileSync(path.join(outputDir, "api-catalog.js"), `/** AUTO-GÉNÉRÉ depuis OpenAPI. */\nexport const API_CATALOG = ${JSON.stringify({ api_contract_version: spec.info?.version, operations: catalog }, null, 2)};\n`);
console.log(`Contrats générés pour API ${spec.info?.version}: ${catalog.length} opérations.`);
