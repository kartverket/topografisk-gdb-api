// A form built from a JSON schema: a collection's /schema or a process's inputs.
import { isFeatureId, isGeometry, referencedCollection } from "./ogc.js";

/** Create an element with properties and children. */
export function h(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

export class SchemaForm {
  /** `editable: false` only shows values; the id field is writable only when `creating`.
   *  `onPick(input, collectionId)` adds a Pick button to fields that reference a collection. */
  constructor(schema, { editable = true, creating = false, onPick } = {}) {
    this.fields = [];
    // A real <form>, so the browser checks required fields and schema limits: element.reportValidity().
    this.element = this.addFields(h("form", { onsubmit: (e) => e.preventDefault() }), schema, [], { editable, creating, onPick });
  }

  addFields(container, schema, path, options) {
    for (const [name, def] of Object.entries(schema.properties ?? {})) {
      if (isGeometry(def)) continue; // drawn on the map instead
      const required = Boolean(schema.required?.includes(name));
      const label = labelText(name, def, required);
      if (def.type === "object" && def.properties) {
        container.append(this.addFields(h("fieldset", {}, h("legend", {}, label)), def, [...path, name], options));
        continue;
      }
      const writable = options.editable && !def.readOnly && (options.creating || !isFeatureId(def));
      const field = { path: [...path, name], def, kind: kindOf(def), writable, initial: "" };
      field.input = Object.assign(inputFor(field), { disabled: !writable, required: required && writable });
      for (const [keyword, attribute] of Object.entries(LIMITS)) {
        if (def[keyword] !== undefined && SCALARS.includes(field.kind)) field.input[attribute] = def[keyword];
      }
      const target = writable && options.onPick && referencedCollection(def);
      const pick = target && h("button", { type: "button", onclick: () => options.onPick(field.input, target) }, "Pick");
      container.append(h("label", { title: def.description ?? "" }, label, pick ? h("div", { className: "row" }, field.input, pick) : field.input));
      this.fields.push(field);
    }
    return container;
  }

  /** Show a feature's properties. Part 5: the id-role property is the feature id. */
  fill(properties, featureId) {
    for (const field of this.fields) {
      const value = field.path.reduce((o, key) => o?.[key], properties) ?? (isFeatureId(field.def) ? featureId : undefined);
      field.input.value = field.initial = toText(field, value);
    }
  }

  /** The writable values as nested properties: all that are filled in, or only
   *  those changed since fill(), with cleared ones as null (a JSON merge patch). */
  read({ changed = false } = {}) {
    const result = {};
    for (const field of this.fields.filter((f) => f.writable)) {
      if (changed && field.input.value === field.initial) continue;
      const value = parse(field) ?? (changed ? null : undefined);
      if (value === undefined) continue;
      const parent = field.path.slice(0, -1).reduce((o, key) => (o[key] ??= {}), result);
      parent[field.path.at(-1)] = value;
    }
    return result;
  }
}

function labelText(name, def, required) {
  const notes = [isFeatureId(def) && "feature id", def.readOnly && "set by server",
    referencedCollection(def) && `ids in ${referencedCollection(def)}`].filter(Boolean);
  return `${name}${required ? " *" : ""}${notes.length ? ` (${notes.join(", ")})` : ""}`;
}

const SCALARS = ["string", "number", "integer"];

function kindOf(def) {
  if (def.enum || def.type === "boolean") return "choice";
  if (def.type === "array" && SCALARS.includes(def.items?.type)) return "list";
  return SCALARS.includes(def.type) ? def.type : "json";
}

const choicesOf = (def) => def.enum ?? [true, false];

// JSON Schema limits that have an HTML equivalent.
const LIMITS = { maxLength: "maxLength", minLength: "minLength", pattern: "pattern", minimum: "min", maximum: "max" };

function inputFor({ def, kind }) {
  if (kind === "choice") return h("select", {}, new Option(""), ...choicesOf(def).map((c) => new Option(String(c))));
  if (kind === "json") return h("textarea", { rows: 3, placeholder: "JSON" });
  if (kind === "list") return h("input", { placeholder: "comma-separated" });
  if (kind !== "string") return h("input", { type: "number", step: kind === "integer" ? 1 : "any" });
  return h("input", def.format === "date" ? { type: "date" } : { placeholder: def.format ?? "" });
}

function toText({ kind }, value) {
  if (value == null) return "";
  if (kind === "list") return value.join(", ");
  return kind === "json" ? JSON.stringify(value) : String(value);
}

/** A field's value as the schema wants it, or undefined when it is empty. */
function parse({ def, kind, input }) {
  const text = input.value.trim();
  if (text === "") return undefined;
  if (kind === "choice") return choicesOf(def).find((choice) => String(choice) === text);
  if (kind === "json") return JSON.parse(text);
  if (kind === "list") {
    const items = text.split(",").map((item) => item.trim()).filter(Boolean);
    return def.items.type === "string" ? items : items.map(Number);
  }
  return kind === "string" ? text : Number(text);
}
