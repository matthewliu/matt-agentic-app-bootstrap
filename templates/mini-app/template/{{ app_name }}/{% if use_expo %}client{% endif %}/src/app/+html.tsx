/**
 * The HTML shell for every static web page. Runs only at export time (Node),
 * never in the browser and never on iOS or Android.
 *
 * - Puts the token CSS variables in the head, so the first paint has the
 *   right colors without JavaScript.
 * - A short inline script reads the saved appearance (`localStorage` key
 *   `appearance`) and the system setting, and sets the `dark` class before
 *   the first paint. It reads nothing else.
 * - Holds no user data: static pages are the same for every visitor.
 */

import { ScrollViewStyleReset, useServerDocumentContext } from "expo-router/html";
import type { PropsWithChildren } from "react";

import { webThemeCss } from "@/design/theme";

// "Reduce motion" in the operating system turns transitions and animations off.
const REDUCED_MOTION_CSS =
  "@media (prefers-reduced-motion: reduce){*,*::before,*::after{" +
  "animation-duration:0.01ms!important;animation-iteration-count:1!important;" +
  "transition-duration:0.01ms!important;scroll-behavior:auto!important}}";

const APPLY_APPEARANCE = `(function(){try{var p=localStorage.getItem("appearance");var d=p==="dark"||(p!=="light"&&window.matchMedia("(prefers-color-scheme: dark)").matches);document.documentElement.classList.toggle("dark",d);}catch(e){}})();`;

export default function Root({ children }: PropsWithChildren) {
  const { headNodes, bodyNodes, htmlAttributes, bodyAttributes } = useServerDocumentContext();
  return (
    <html lang="en" {...htmlAttributes}>
      <head>
        <meta charSet="utf-8" />
        <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
        {/* Both values are constants built from this file and tokens.ts, never request data. */}
        <script dangerouslySetInnerHTML={{ __html: APPLY_APPEARANCE }} />
        <style dangerouslySetInnerHTML={{ __html: webThemeCss() + REDUCED_MOTION_CSS }} />
        <ScrollViewStyleReset />
        {headNodes}
      </head>
      <body {...bodyAttributes}>
        {children}
        {bodyNodes}
      </body>
    </html>
  );
}
