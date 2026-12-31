import type { ProviderEndpointFields } from '../../api/types';

export const TRACE_ENGINE_PAGE = 'https://www.yourtraceapp.com/engine/';

/** A saved server that Connect Trace Engine made: its id, at an address on this computer. */
export function isTraceEngine(
  fields: Pick<ProviderEndpointFields, 'endpoint_id' | 'base_url'>,
) {
  return (
    /^trace-engine(-\d+)?$/.test(fields.endpoint_id) &&
    /^http:\/\/127\.0\.0\.1[:/]/.test(fields.base_url)
  );
}
