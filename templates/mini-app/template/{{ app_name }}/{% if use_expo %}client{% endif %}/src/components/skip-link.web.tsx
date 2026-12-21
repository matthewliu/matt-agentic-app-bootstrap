/** Web only: the first Tab stop jumps past the header to the main content. */
export function SkipLink() {
  return (
    <a
      href="#main"
      className="absolute left-md top-md z-50 -translate-y-24 rounded-md bg-accent px-lg py-sm font-body text-on-accent focus:translate-y-0 focus:outline-none focus:ring-2 focus:ring-focus"
    >
      Skip to main content
    </a>
  );
}
