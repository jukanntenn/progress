/**
 * RJSF base-ui theme: { templates, widgets, fields } aggregate consumed by
 * ``withTheme`` — the config editor renders every section through this.
 */

import { generateTemplates } from './Templates/Templates'
import { generateWidgets } from './Widgets/Widgets'
import { generateFields } from './Fields/Fields'

export function generateTheme() {
  return {
    templates: generateTemplates(),
    widgets: generateWidgets(),
    fields: generateFields(),
  }
}

export default generateTheme()
