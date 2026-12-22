// Document types whose text is a speech transcript with "## " chapters (YouTube
// captions, a Spotify episode saved as "movie"). They share one review flow.
export const isTranscriptType = (documentType: unknown): boolean =>
  documentType === "youtube" || documentType === "movie";
