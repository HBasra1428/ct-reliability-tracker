// Mirror of ctrt.export.writer.safe_id: percent-encode (UTF-8, uppercase hex) everything outside
// [A-Za-z0-9._-]. encodeURIComponent also leaves ! ~ * ' ( ) alone, so those are encoded here.
export const safeId = (id: string): string =>
  encodeURIComponent(id).replace(
    /[!~*'()]/g,
    (c) => '%' + c.charCodeAt(0).toString(16).toUpperCase().padStart(2, '0'),
  )
