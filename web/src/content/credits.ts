/** Sources of the demo library, based on eval/corpus.json. Keep the two in step. */
export type Credit = {
  title: string;
  libraryName: string;
  attribution: string;
  sourceUrl: string;
  license: string;
  licenseUrl: string;
  changes: string;
};

const CS50_2025 = "https://cs50.harvard.edu/x/2025/license/";
const DOUG_LLOYD = "CS50, Harvard University; presented by Doug Lloyd";
const MUXED_CAPTIONS = "Muxed the official English SRT as a mov_text subtitle track";

export const CREDITS: Credit[] = [
  {
    title: "Open Digital Mentor product demo",
    libraryName: "open-digital-mentor-prism",
    attribution: "Open Digital Mentor contributors; video retains its visible character-asset attribution card",
    sourceUrl: "https://github.com/cendywang/open-digital-mentor",
    license: "CC BY-SA 4.0",
    licenseUrl: "https://creativecommons.org/licenses/by-sa/4.0/",
    changes: "Converted full-range H.264/yuvj420p to limited-range H.264/yuv420p for Prism's browser-video contract; no audio or content edits.",
  },
  {
    title: "CS50 SQL lecture: Python database connection",
    libraryName: "cs50-sql-connection",
    attribution: "CS50, Harvard University; lecture by David J. Malan",
    sourceUrl: "https://cs50.harvard.edu/x/2024/weeks/7/",
    license: "CC BY-NC-SA 4.0",
    licenseUrl: "https://cs50.harvard.edu/x/2024/license/",
    changes: "Excerpted, transcoded to browser-compatible H.264/yuv420p and AAC, and removed a timecode data stream.",
  },
  {
    title: "CS50 SQL lecture: quick-check excerpt",
    libraryName: "cs50-sql-quick-check",
    attribution: "CS50, Harvard University; lecture by David J. Malan",
    sourceUrl: "https://cs50.harvard.edu/x/2024/weeks/7/",
    license: "CC BY-NC-SA 4.0",
    licenseUrl: "https://cs50.harvard.edu/x/2024/license/",
    changes: "A two-minute excerpt starting 30 seconds into the SQL lecture clip above.",
  },
  {
    title: "CS50 short: CSS",
    libraryName: "cs50-css-captioned",
    attribution: DOUG_LLOYD,
    sourceUrl: "https://cs50.harvard.edu/x/2025/shorts/css/",
    license: "CC BY-NC-SA 4.0",
    licenseUrl: CS50_2025,
    changes: `${MUXED_CAPTIONS}; video and audio were copied.`,
  },
  {
    title: "CS50 short: AJAX",
    libraryName: "cs50-ajax-captioned",
    attribution: DOUG_LLOYD,
    sourceUrl: "https://cs50.harvard.edu/x/2025/shorts/ajax/",
    license: "CC BY-NC-SA 4.0",
    licenseUrl: CS50_2025,
    changes: `${MUXED_CAPTIONS}; video and audio were copied.`,
  },
  {
    title: "CS50 short: TCP",
    libraryName: "cs50-tcp-captioned",
    attribution: DOUG_LLOYD,
    sourceUrl: "https://cs50.harvard.edu/x/2025/shorts/tcp/",
    license: "CC BY-NC-SA 4.0",
    licenseUrl: CS50_2025,
    changes: `${MUXED_CAPTIONS} and removed a timecode data stream; video and audio were copied.`,
  },
];
