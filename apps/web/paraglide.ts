import { paraglideVitePlugin } from "@inlang/paraglide-js";

// A visitor gets the interface in their browser's language when we have it (English or
// Italian), English otherwise; a PARAGLIDE_LOCALE cookie overrides both.
export const paraglide = () =>
	paraglideVitePlugin({
		project: "./project.inlang",
		outdir: "./src/paraglide",
		strategy: ["cookie", "preferredLanguage", "baseLocale"],
	});
