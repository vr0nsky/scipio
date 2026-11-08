/** APP_ICON value that selects the Scipio icon set committed to public/icons/. */
export const SCIPIO_ICON = "/icons/scipio-96.png";

export function isScipioIcon(icon: string | undefined): boolean {
	return icon === SCIPIO_ICON;
}

export const SCIPIO_HEAD_ICONS = [
	{ rel: "icon", type: "image/x-icon", href: "/icons/scipio-fav.ico" },
	{ rel: "icon", type: "image/png", sizes: "32x32", href: "/icons/scipio-fav-32.png" },
	{ rel: "icon", type: "image/png", sizes: "96x96", href: "/icons/scipio-fav-96.png" },
	// iOS fills transparency with black, which would hide a black logo.
	{ rel: "apple-touch-icon", href: "/icons/scipio-apple-touch.png" },
];

export const SCIPIO_MANIFEST_ICONS = [
	{ src: "/icons/scipio-192.png", sizes: "192x192", type: "image/png" },
	{ src: "/icons/scipio-512.png", sizes: "512x512", type: "image/png" },
	{ src: "/icons/scipio-maskable-192.png", sizes: "192x192", type: "image/png", purpose: "maskable" },
	{ src: "/icons/scipio-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
];
