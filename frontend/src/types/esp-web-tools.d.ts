import type * as React from "react";

// The custom element is registered at runtime by the esp-web-tools module.
declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "esp-web-install-button": React.DetailedHTMLProps<
        React.HTMLAttributes<HTMLElement>,
        HTMLElement
      > & { manifest?: string };
    }
  }
}
