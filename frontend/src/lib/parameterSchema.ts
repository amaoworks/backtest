export interface ParameterSchema {
  $defs?: Record<string, ParameterSchema>;
  $ref?: string;
  type?:
    "object" | "array" | "string" | "number" | "integer" | "boolean" | "null";
  properties?: Record<string, ParameterSchema>;
  required?: string[];
  additionalProperties?: boolean;
  items?: ParameterSchema;
  minItems?: number;
  maxItems?: number;
  minimum?: number;
  maximum?: number;
  exclusiveMinimum?: number;
  minLength?: number;
  maxLength?: number;
  multipleOf?: number;
  pattern?: string;
  enum?: unknown[];
  const?: unknown;
  anyOf?: ParameterSchema[];
  oneOf?: ParameterSchema[];
  discriminator?: { propertyName: string; mapping: Record<string, string> };
  "x-max-depth"?: number;
  "x-max-conditions"?: number;
}

export interface ParameterIssue {
  field: string;
  message: string;
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function multipleOf(value: number, step: number): boolean {
  const rounded = Math.round(value / step) * step;
  return (
    Math.abs(value - rounded) <=
    Math.max(1e-9, Math.abs(value) * Number.EPSILON * 2)
  );
}

// The parameter catalog supplies Pydantic's schema. Only the keywords used by
// parameter models are needed here. The API performs authoritative validation.
export function validateParameterSchema(
  root: ParameterSchema,
  value: unknown,
): ParameterIssue | null {
  function visit(
    schema: ParameterSchema,
    input: unknown,
    field: string,
  ): ParameterIssue | null {
    const issue = (message: string, child?: string): ParameterIssue => ({
      field: child ? [field, child].filter(Boolean).join(".") : field,
      message,
    });
    const resolve = (ref: string) => root.$defs?.[ref.slice("#/$defs/".length)];
    if (schema.$ref) {
      const target = resolve(schema.$ref);
      return target ? visit(target, input, field) : issue("无法读取规则定义。");
    }
    if (schema.discriminator && isRecord(input)) {
      const { propertyName, mapping } = schema.discriminator;
      const tag = input[propertyName];
      const target =
        typeof tag === "string" && Object.hasOwn(mapping, tag)
          ? resolve(mapping[tag])
          : undefined;
      return target
        ? visit(target, input, field)
        : issue("请选择有效选项。", propertyName);
    }
    const variants = schema.anyOf ?? schema.oneOf;
    if (variants) {
      const errors = variants.map((variant) => visit(variant, input, field));
      return errors.includes(null) ? null : errors[0];
    }
    if (Object.hasOwn(schema, "const") && input !== schema.const) {
      return issue(`必须为 ${String(schema.const)}。`);
    }
    if (schema.enum && !schema.enum.includes(input))
      return issue("请选择有效选项。");

    switch (schema.type) {
      case "object": {
        if (!isRecord(input)) return issue("需要一组字段。");
        for (const key of schema.required ?? []) {
          if (!Object.hasOwn(input, key)) return issue("此项必填。", key);
        }
        for (const [key, child] of Object.entries(input)) {
          const property = schema.properties?.[key];
          if (!property || !Object.hasOwn(schema.properties ?? {}, key)) {
            if (schema.additionalProperties === false)
              return issue("此项不受支持。", key);
            continue;
          }
          const error = visit(property, child, issue("", key).field);
          if (error) return error;
        }
        break;
      }
      case "array": {
        if (!Array.isArray(input)) return issue("需要一个列表。");
        if (schema.minItems != null && input.length < schema.minItems) {
          return issue(`至少需要 ${schema.minItems} 项。`);
        }
        if (schema.maxItems != null && input.length > schema.maxItems) {
          return issue(`最多允许 ${schema.maxItems} 项。`);
        }
        const item = schema.items;
        if (item) {
          for (const [index, child] of input.entries()) {
            const error = visit(item, child, issue("", String(index)).field);
            if (error) return error;
          }
        }
        break;
      }
      case "integer":
      case "number":
        if (typeof input !== "number" || !Number.isFinite(input))
          return issue("请输入有效数值。");
        if (schema.type === "integer" && !Number.isInteger(input))
          return issue("请输入整数。");
        if (schema.minimum != null && input < schema.minimum)
          return issue(`不得低于 ${schema.minimum}。`);
        if (schema.exclusiveMinimum != null && input <= schema.exclusiveMinimum)
          return issue(`必须大于 ${schema.exclusiveMinimum}。`);
        if (schema.maximum != null && input > schema.maximum)
          return issue(`不得高于 ${schema.maximum}。`);
        if (
          schema.multipleOf != null &&
          !multipleOf(input, schema.multipleOf)
        ) {
          return issue(`数值必须为 ${schema.multipleOf} 的倍数。`);
        }
        break;
      case "string":
        if (typeof input !== "string") return issue("请输入文字。");
        if (schema.minLength != null && input.trim().length < schema.minLength)
          return issue("此项必填。");
        if (
          schema.maxLength != null &&
          Array.from(input).length > schema.maxLength
        )
          return issue(`最多允许 ${schema.maxLength} 个字符。`);
        if (schema.pattern && !new RegExp(schema.pattern, "u").test(input)) {
          return issue(
            field.startsWith("legs.") && field.endsWith(".id")
              ? "腿 ID 只能使用英文字母、数字和下划线。"
              : "指标名称须以英文字母或下划线开头，最多 24 个英文字母、数字或下划线。",
          );
        }
        break;
      case "boolean":
        if (typeof input !== "boolean") return issue("请选择开或关。");
        break;
      case "null":
        if (input !== null) return issue("此项应为空。");
    }
    return null;
  }

  return visit(root, value, "");
}
