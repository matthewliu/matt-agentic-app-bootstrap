/**
 * Read a streamed API reply as text. Both session adapters use this for
 * `apiStream` after the request passed its credential and status checks.
 */

import { ApiError } from "./types";

export const DEFAULT_STREAM_ACCEPT = "text/event-stream";

/** The media type of a `Content-Type` value, without parameters, in lower case. */
export function mediaType(contentType: string | null): string {
  return (contentType ?? "").split(";", 1)[0]?.trim().toLowerCase() ?? "";
}

/**
 * Check that a 2xx reply has the requested media type, then return its body
 * as text chunks. A wrong type throws `ApiError` before any chunk is read and
 * cancels the body, so the connection is released.
 */
export function streamText(response: Response, accept: string): AsyncIterable<string> {
  if (mediaType(response.headers.get("content-type")) !== mediaType(accept) || !response.body) {
    void response.body?.cancel().catch(() => {});
    throw new ApiError(response.status, "unexpected_content_type");
  }
  return decodeChunks(response.body);
}

/**
 * Decode UTF-8 chunks as they arrive. One decoder in streaming mode keeps a
 * character that is split across two chunks whole. Leaving the loop early
 * (`break`, `return`, or a throw in the loop body) cancels the stream.
 */
async function* decodeChunks(body: ReadableStream<Uint8Array>): AsyncGenerator<string> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let done = false;
  try {
    while (true) {
      const result = await reader.read();
      if (result.done) break;
      const text = decoder.decode(result.value, { stream: true });
      if (text) yield text;
    }
    done = true;
    const rest = decoder.decode();
    if (rest) yield rest;
  } finally {
    if (!done) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
