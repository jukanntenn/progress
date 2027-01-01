/**
 * RJSF custom fields: object schemas that render as purpose-built editors
 * instead of a generic nested form, selected through ``ui:field``.
 */

import { OidcSetupField } from '@/components/config/OidcSetupField'

export function generateFields() {
  return {
    OidcSetupField,
  }
}

export default generateFields()
