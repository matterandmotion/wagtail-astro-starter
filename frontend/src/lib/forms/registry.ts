// The form definitions the Worker's form endpoint needs, by form id: which
// fields to accept, where to send the notification, where to send the
// visitor back to. The pages loader writes it to src/generated/forms.json on
// every content sync, from the whole content store (which is complete after
// each sync, incremental or not), and only the form endpoint imports it, so
// it ends up in the Worker bundle and never in the public assets.
import { z } from 'astro/zod';
import { formFieldSchema, formSchema, sitePath, type Entry } from '../cms/schemas.ts';

/** What validation and the notification need of a field; not its help text or default. */
export const registryFieldSchema = formFieldSchema.pick({ name: true, label: true, type: true, required: true, choices: true });

export const formDefinitionSchema = z.object({
  id: z.number().int().positive(),
  title: z.string(),
  path: sitePath,
  fields: z.array(registryFieldSchema).min(1),
  notification: formSchema.shape.notification,
});

export const formRegistrySchema = z.record(z.string().regex(/^[1-9][0-9]*$/), formDefinitionSchema);

export type RegistryField = z.infer<typeof registryFieldSchema>;
export type FormDefinition = z.infer<typeof formDefinitionSchema>;
export type FormRegistry = z.infer<typeof formRegistrySchema>;

/**
 * Every form page's definition, keyed by form id, in id order (stable output).
 * A form without fields (published before the admin required one) renders no
 * form, so it accepts no submissions either.
 */
export function buildFormRegistry(entries: Iterable<Entry>): FormRegistry {
  const definitions: FormDefinition[] = [];
  for (const entry of entries) {
    if (entry.type !== 'pages.FormPage' || entry.data.form.fields.length === 0) continue;
    const { id, fields, notification } = entry.data.form;
    definitions.push({ id, title: entry.title, path: entry.path, fields, notification });
  }
  definitions.sort((a, b) => a.id - b.id);
  const registry: FormRegistry = {};
  for (const definition of definitions) {
    const key = String(definition.id);
    if (registry[key]) {
      throw new Error(`Form id ${key} is used by both ${registry[key].path} and ${definition.path}.`);
    }
    registry[key] = definition;
  }
  return formRegistrySchema.parse(registry);
}

export function serializeFormRegistry(registry: FormRegistry): string {
  return `${JSON.stringify(registry, null, 2)}\n`;
}
