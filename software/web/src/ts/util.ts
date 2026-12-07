/* esp32-firmware
 * Copyright (C) 2020-2021 Erik Fleckstein <erik@tinkerforge.com>
 *
 * This library is free software; you can redistribute it and/or
 * modify it under the terms of the GNU Lesser General Public
 * License as published by the Free Software Foundation; either
 * version 2 of the License, or (at your option) any later version.
 *
 * This library is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU
 * Lesser General Public License for more details.
 *
 * You should have received a copy of the GNU Lesser General Public
 * License along with this library; if not, write to the
 * Free Software Foundation, Inc., 59 Temple Place - Suite 330,
 * Boston, MA 02111-1307, USA.
 */

import { ComponentChildren, createRef, RefObject } from "preact";
import * as API from "./api";
import { __, get_active_language, removeUnicodeHacks, translate_raw } from "./translation";
import { AsyncModal } from "./components/async_modal";
import { api_cache } from "./api_defs";
import { batch, signal, Signal } from "@preact/signals-core";
import { deepSignal, DeepSignal } from "deepsignal";
import Median from "median-js-bridge";

export const IPV4_ADDRESS_PATTERN = "(?:(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9][0-9]?|0)\\.){3}(?:25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9][0-9]?|0)";

export const IPV6_ADDRESS_PATTERN = "(?:(?:[A-Fa-f0-9]{1,4}:){7}[A-Fa-f0-9]{1,4}|(?:[A-Fa-f0-9]{1,4}:){1,7}:|(?:[A-Fa-f0-9]{1,4}:){1,6}:[A-Fa-f0-9]{1,4}|(?:[A-Fa-f0-9]{1,4}:){1,5}(?::[A-Fa-f0-9]{1,4}){1,2}|(?:[A-Fa-f0-9]{1,4}:){1,4}(?::[A-Fa-f0-9]{1,4}){1,3}|(?:[A-Fa-f0-9]{1,4}:){1,3}(?::[A-Fa-f0-9]{1,4}){1,4}|(?:[A-Fa-f0-9]{1,4}:){1,2}(?::[A-Fa-f0-9]{1,4}){1,5}|[A-Fa-f0-9]{1,4}:(?:(?::[A-Fa-f0-9]{1,4}){1,6})|:(?:(?::[A-Fa-f0-9]{1,4}){1,7}|:)|(?:[A-Fa-f0-9]{1,4}:){1,4}:(?:25[0-5]|2[0-4][0-9]|[1-9]?[0-9])(?:\\.(?:25[0-5]|2[0-4][0-9]|[1-9]?[0-9])){3})";

// CIDR patterns - IP address followed by /prefix
export const IPV4_CIDR_PATTERN = "(?:" + IPV4_ADDRESS_PATTERN + ")\\/(?:3[0-2]|[12]?[0-9])";
export const IPV6_CIDR_PATTERN = "(?:" + IPV6_ADDRESS_PATTERN + ")\\/(?:12[0-8]|1[01][0-9]|[1-9]?[0-9])";

export const UINT16_PATTERN = "(?:6553[0-5]|655[0-2][0-9]|65[0-4][0-9]{2}|6[0-4][0-9]{3}|[1-5][0-9]{4}|[1-9][0-9]{0,3}|0)";

export function reboot() {
    API.call("reboot", null, () => "").then(() => postReboot(__("util.reboot_title"), __("util.reboot_text")));
}

// react-bootstrap's Variant adds | string as the last union variant m(
type StrictVariant = 'primary' | 'secondary' | 'success' | 'danger' | 'warning' | 'info' | 'dark' | 'light';

let alerts: DeepSignal<Array<{id: string, variant: StrictVariant, title: () => ComponentChildren, text: () => ComponentChildren}>> = deepSignal([]);

let statusAlerts: DeepSignal<Array<{id: string, variant: StrictVariant, moduleName: () => ComponentChildren, text: () => ComponentChildren, onClose?: () => void}>> = deepSignal([]);

export function get_alerts() {
    return alerts;
}

export function get_status_alerts() {
    return statusAlerts;
}

export function add_alert(id: string, variant: StrictVariant, title: () => ComponentChildren, text: () => ComponentChildren) {
    let idx = alerts.findIndex((alert) => alert.id == id);
    let alert = {id: id, variant: variant, title: title, text: text};

    if (idx >= 0) {
        alerts[idx] = alert;
    }
    else {
        alerts.push(alert);
    }
}

export function add_status_alert(id: string, variant: StrictVariant, moduleName: () => ComponentChildren, text: () => ComponentChildren, onClose?: () => void) {
    let idx = statusAlerts.findIndex((alert) => alert.id == id);
    let alert = {id, variant, moduleName, text, onClose};

    if (idx >= 0) {
        statusAlerts[idx] = alert;
    }
    else {
        statusAlerts.push(alert);
    }
}

export function remove_alert(id: string) {
    let idx = alerts.findIndex((alert) => alert.id == id);

    if (idx >= 0) {
        alerts.splice(idx, 1);
    }
}

export function remove_status_alert(id: string) {
    let idx = statusAlerts.findIndex((alert) => alert.id == id);

    if (idx >= 0) {
        statusAlerts.splice(idx, 1);
    }
}

export function format_timespan_ms(ms: number, opts?: {replace_zero_with?: string, replace_u32max_with?: string}) {
    if (opts !== undefined && opts.replace_zero_with !== undefined && ms == 0)
        return opts.replace_zero_with;

    if (opts !== undefined && opts.replace_u32max_with !== undefined && ms == 0xFFFFFFFF)
        return opts.replace_u32max_with;

    return format_timespan(ms / 1000);
}

export function format_timespan(secs: number) {
    secs = Math.floor(secs);

    let days = 0;
    let hours = 0;
    let mins = 0;

    let dayString = "";
    let hourString = "";
    let minString = "";
    let secString = "";

    if (secs >= 60 * 60 * 24) {
        days = Math.floor(secs / (60 * 60 * 24));
        if (days > 1) {
            dayString = days + ` ${__("days")}, `;
        } else if (days > 0) {
            dayString = days + ` ${__("day")}, `;
        }
        secs %= 60 * 60 * 24;
    }

    if (secs >= 60 * 60) {
        hours = Math.floor(secs / (60 * 60));
        if (hours >= 10) {
            hourString = hours + ":";
        } else {
            hourString = "0" + hours + ":";
        }
        secs %= 60 * 60;
    } else {
        hourString = "00:";
    }

    if (secs >= 60) {
        mins = Math.floor(secs / 60);
        if (mins >= 10) {
            minString = mins + ":";
        } else {
            minString = "0" + mins + ":";
        }
        secs %= 60;
    } else {
        minString = "00:";
    }

    if (secs >= 10) {
        secString = secs.toString();
    } else {
        secString = "0" + secs;
    }

    return dayString + hourString + minString + secString;
}

let number_formats: {[id: number]: Intl.NumberFormat} = {};

export function toLocaleFixed(i: number, fractionDigits?: number) {
    if (fractionDigits === undefined) {
        fractionDigits = 0;
    }

    if (!number_formats[fractionDigits]) {
        number_formats[fractionDigits] = new Intl.NumberFormat(undefined, {minimumFractionDigits: fractionDigits, maximumFractionDigits: fractionDigits});
    }

    return number_formats[fractionDigits].format(i);
}

let wsReconnectTimeout: number = null;
let wsReconnectCallback: () => void = null;
let ws: WebSocket = null;

const RECONNECT_TIME = 12000;

export function addApiEventListener<T extends keyof API.EventMap>(type: T, listener: (this: API.APIEventTarget, ev: API.EventMap[T]) => any, options?: boolean | AddEventListenerOptions) {
    eventTarget.addEventListener(type, listener, options);
    if (api_cache[type])
    {
        API.trigger(type, eventTarget);
    }
}

export function addApiEventListener_unchecked(type: string, callback: EventListenerOrEventListenerObject, options?: boolean | AddEventListenerOptions): void {
    eventTarget.addEventListener_unchecked(type, callback, options);
    let api_cache_any = api_cache as any;
    if (api_cache_any[type]) {
        API.trigger_unchecked(type, eventTarget);
    }
}

export let eventTarget: API.APIEventTarget = new API.APIEventTarget();

let active_sub_page: Signal<string> = signal("");

export function get_active_sub_page() {
    return active_sub_page.value;
}

export function set_active_sub_page(sub_page: string) {
    active_sub_page.value = sub_page;
}

let allow_render: Signal<boolean> = signal(false);

export function render_allowed() {
    return allow_render.value;
}

let caps_active: Signal<boolean> = signal(false);
// True IFF we've seen a CapsLock keydown event while caps_active was false.
// We have to ignore the first CapsLock keyup event after the CapsLock keydown event that activates the caps lock.
let ignore_caps_key_up: boolean = false;

export function capsLockActive() {
    return caps_active.value;
}

function checkCapsLock(e: MouseEvent | KeyboardEvent) {
    // Browser-generated events always have getModifierState(), but injected events from password managers often do not.
    // Assume that injected events don't use CapsLock
    if (!e.getModifierState) {
        return;
    }

    const is_mouse_event = e instanceof MouseEvent;

    // Ignore clicks on drop-down menus and options within, as capslock will be reported as off while the menu is shown.
    if (is_mouse_event && ((e.target as Element).tagName.toLowerCase() == "select") || (e.target as Element).tagName.toLowerCase() == "option") {
        return;
    }

    // If caps is currently not pressed and we see a CapsLock keydown,
    // caps is active and we have to ignore the caps key up in the other event handler.
    if (!is_mouse_event && !caps_active.value && e.key == "CapsLock") {
        caps_active.value = true;
        ignore_caps_key_up = true;
        return;
    }

    caps_active.value = e.getModifierState('CapsLock');
}

function checkCapsLockKeyUp(e: KeyboardEvent) {
    if (caps_active.value && e.key == "CapsLock") {
        if (ignore_caps_key_up) {
            ignore_caps_key_up = false;
        } else {
            caps_active.value = false;
        }
    }
}

export function initCapsLockCheck() {
    // macOS has a capslock indicator (and drops some keydown/up events)
    if (navigator.userAgent.includes("Mac"))
        return;

    document.addEventListener("keydown", checkCapsLock);
    document.addEventListener("click", checkCapsLock);

    document.addEventListener("keyup", checkCapsLockKeyUp);
}

let date_now: Signal<number> = signal(Date.now());
window.setInterval(() => {
    let new_date_now = Date.now();

    if (Math.floor(new_date_now / 60000) != Math.floor(date_now.value / 60000)) {
        date_now.value = new_date_now;
    }
}, 1000);

export function get_date_now_1m_update_rate() {
    return date_now.value;
}

export let remoteAccessMode = window.top !== window.self;
const path = location.origin;
export let connection_id = "";
let iframe_timeout: number = null;
let iframe_timeout_ms = 1500;

window.addEventListener("message", (e) => {
    if (iframe_timeout != null) {
        window.clearTimeout(iframe_timeout);
        iframe_timeout = null;
    }
    if (typeof e.data === "string") {
        if (iFrameSocketCb) {
            iFrameSocketCb(e);
        }
    } else if (e.data && e.data.connection_id) {
        connection_id = e.data.connection_id;
    }
});

if (remoteAccessMode) {
    window.parent.postMessage("webinterface_loaded");
    iframe_timeout = window.setTimeout(() => {
        remoteAccessMode = false;
    }, iframe_timeout_ms);
}

export function is_warp_app(): boolean {
    return /warpapp-(android|ios)/.test(navigator.userAgent);
}

// iOS WARP app: When a charger is opened directly on the local network, the
// native message-handler bridge is unavailable, because iOS App-Bound Domains
// forbid script injection / message handlers outside of my.warp-charger.com.
// Provide a one-way fallback for tinkerforge_devices.resetToDevices()
// via a custom URL scheme that the native app intercepts. Only installed if the
// native bridge did not already inject itself (i.e. in remote/app-bound mode).
if (/warpapp-ios/.test(navigator.userAgent) && !window.tinkerforge_devices) {
    window.tinkerforge_devices = {
        resetToDevices: () => { window.location.href = "x-warp-bridge://devices/resetToDevices"; },
    };
}

export function closeRemoteConnection() {
    window.parent.postMessage("close");
}

let iFrameSocketCb: (data: any) => void = null;

function iFrameSocketInit(first: boolean, keep_as_first: boolean, continuation: (ws: WebSocket | undefined, eventTarget: API.APIEventTarget) => void) {
    if (!first) {
        add_alert("event_connection_lost", "warning",  () => __("util.event_connection_lost_title"),() =>  __("util.event_connection_lost"))
    }
    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
    }
    wsReconnectCallback = () => setupEventSource(keep_as_first ? first : false, keep_as_first, continuation, true)
    wsReconnectTimeout = window.setTimeout(wsReconnectCallback, RECONNECT_TIME);

    iFrameSocketCb = wsOnMessageCallback;
    continuation(undefined, eventTarget);
}

let last_features: any = null;

let boot_time_ms: number = null;

// Network latency only makes the estimate later. Keep the earliest one
// unless it jumps forward by more than a second (reboot, clock change or drift).
function update_boot_time(uptime_ms: number) {
    const estimate = Date.now() - uptime_ms;

    if (boot_time_ms === null || estimate < boot_time_ms || estimate > boot_time_ms + 1000) {
        boot_time_ms = estimate;
    }
}

export function uptime_ms_to_date_ms(uptime_ms: number) {
    return boot_time_ms + uptime_ms;
}

export function estimated_uptime_ms() {
    return Date.now() - boot_time_ms;
}

// Copy of keep_as_first parameter of setupEventSource
let k_a_f: boolean;
const wsOnMessageCallback = (e: MessageEvent) => {
    if(!k_a_f)
        remove_alert("event_connection_lost");

    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
    }

    wsReconnectTimeout = window.setTimeout(wsReconnectCallback, RECONNECT_TIME);

    let topics: any[] = [];
    let end_marker_found = (e.data as string).includes("\n\n");
    let messages = (e.data as string).trim();

    batch(() => {
        for (let item of messages.split("\n")) {
            let obj;

            try {
                obj = JSON.parse(item);
            }
            catch (err) {
                console.log("Received malformed JSON:", err, "-->", item);
                return;
            }

            if (!("topic" in obj) || !("payload" in obj)) {
                console.log("Received malformed event:", obj);
                return;
            }

            if (obj["topic"] == "info/version") {
                let version = API.get("info/version");

                if (hasValue(version) && "firmware" in obj["payload"] && version.firmware !== obj["payload"].firmware) {
                    window.location.reload();
                    return;
                }
            }

            if (obj["topic"] == "info/features") {
                if (last_features != null) {
                    for (let x of last_features) {
                        if ((obj["payload"] as string[]).indexOf(x) != -1)
                            continue;
                        // A feature was removed.
                        // This is only allowed when the device restarts.
                        // Reload the web interface because we assume that features are never removed.
                        window.location.reload();
                        return;
                    }
                }
                last_features = obj["payload"];
            }

            if (obj["topic"] == "info/keep_alive") {
                update_boot_time(obj["payload"].uptime);
            }

            topics.push(obj["topic"]);
            API.update(obj["topic"], obj["payload"]);
        }

        if (allow_render.peek()) {
            for (let topic of topics) {
                API.trigger(topic, eventTarget);
            }
        }
        else if (end_marker_found) {
            API.trigger_all(eventTarget);
            allow_render.value = true;
        }
    });
};

export function setupEventSource(first: boolean, keep_as_first: boolean, continuation: (ws: WebSocket, eventTarget: API.APIEventTarget) => void, isIframe?: boolean) {
    k_a_f = keep_as_first;
    if (remoteAccessMode) {
        if (iframe_timeout != null) {
            // We are currently checking whether the iframe parent is the remote access page.
            // Retry after the check is done.
            window.setTimeout(() => setupEventSource(first, keep_as_first, continuation, isIframe), iframe_timeout_ms);
        } else {
            pauseWebSockets();
            iFrameSocketInit(first, keep_as_first, continuation);
            window.parent.postMessage("initIFrame", "*");
            return;
        }
    }

    if (!first) {
        add_alert("event_connection_lost", "warning",  () => __("util.event_connection_lost_title"), () => __("util.event_connection_lost"))
    }
    console.log("Connecting to web socket");
    if (ws != null) {
        ws.close();
        ws = null;
    }
    ws = new WebSocket((location.protocol == 'https:' ? 'wss://' : 'ws://') + location.host + '/ws');

    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
    }
    wsReconnectCallback = () => setupEventSource(keep_as_first ? first : false, keep_as_first, continuation)
    wsReconnectTimeout = window.setTimeout(wsReconnectCallback, RECONNECT_TIME);

    ws.onmessage = wsOnMessageCallback;

    continuation(ws, eventTarget);
}

export function pauseWebSockets() {
    if (remoteAccessMode) {
        window.parent.postMessage("pauseWS");
    }
    else if (ws !== null) {
        ws.close();
        ws = null;
    }

    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
        wsReconnectTimeout = null;
    }
}

export function resumeWebSockets() {
    wsReconnectCallback();
}

let reload_timeout: number = null;

export function postReboot(alert_title: string, alert_text: string) {
    if (ws !== null) {
        ws.close();
        ws = null;
    }

    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
        wsReconnectTimeout = null;
    }

    add_alert("reboot", "success", () => alert_title, () => alert_text);

    if (reload_timeout != null) {
        window.clearTimeout(reload_timeout);
    }

    // Wait 5 seconds before starting the reload/reconnect logic, to make sure the reboot has actually started yet.
    // Else it sometimes happens, that we reconnect _before_ the reboot starts.
    reload_timeout = window.setTimeout(() => whenLoggedInElseReload(() =>
        setupEventSource(true, true, (ws, eventSource) => {
                // It is a bit of a hack to use version here, but
                // as opposed to keep-alive, version was already there in the first version.
                // so this will even work if downgrading to an version older than
                // 1.1.0
                eventSource.addEventListener_unchecked('info/version', function (e) {
                    window.location.reload();
                }, false);})
    ), 5000);
}

let loginReconnectTimeout: number = null;

export function ifLoggedInElse(if_continuation: () => void, else_continuation: () => void) {
    if (!remoteAccessMode || connection_id.length > 0) {
        download("/login_state", true)
            .catch(e => new Blob(["Logged in"]))
            .then(blob => blob.text())
            .then(text => text == "Logged in" ? if_continuation() : else_continuation());
    } else {
        window.setTimeout(() => ifLoggedInElse(if_continuation, else_continuation));
    }
}

export function ifLoggedInElseReload(continuation: () => void) {
    ifLoggedInElse(continuation, () => {
        window.location.reload();
    });
}

export function whenLoggedInElseReload(continuation: () => void) {
    if (loginReconnectTimeout != null) {
        window.clearTimeout(loginReconnectTimeout);
        loginReconnectTimeout = null;
    }

    if (wsReconnectTimeout != null) {
        window.clearTimeout(wsReconnectTimeout);
        wsReconnectTimeout = null;
    }

    loginReconnectTimeout = window.setTimeout(
        () => ifLoggedInElseReload(
            () => {
                window.clearTimeout(loginReconnectTimeout);
                loginReconnectTimeout = null;
                continuation();
            }),
        RECONNECT_TIME);

    ifLoggedInElseReload(() => {
        window.clearTimeout(loginReconnectTimeout);
        loginReconnectTimeout = null;
        continuation();
    });
}

export function iso8601ButLocal(date: Date) {
    const offset = date.getTimezoneOffset() * 60 * 1000;
    const local =  date.getTime() - offset;
    const dateLocal = new Date(local);
    return dateLocal.toISOString().slice(0, -1);
}

const INDEX_BY_CODE_POINT = new Map([
	[338, 12],
	[339, 28],
	[352, 10],
	[353, 26],
	[376, 31],
	[381, 14],
	[382, 30],
	[402, 3],
	[710, 8],
	[732, 24],
	[8211, 22],
	[8212, 23],
	[8216, 17],
	[8217, 18],
	[8218, 2],
	[8220, 19],
	[8221, 20],
	[8222, 4],
	[8224, 6],
	[8225, 7],
	[8226, 21],
	[8230, 5],
	[8240, 9],
	[8249, 11],
	[8250, 27],
	[8364, 0],
	[8482, 25]
]);

// Based on https://www.npmjs.com/package/windows-1252
export const win1252Encode = (input: string) => {
    // Undo the insertion of unicode soft hyphen characters.
    // Those can't be encoded in cp1252
    input = input.replace(/\u00AD/g, "");
	const length = input.length;
	const result = new Uint8Array(length);
	for (let index = 0; index < length; index++) {
		const codePoint = input.charCodeAt(index);
		// “If `code point` is an ASCII code point, return a byte whose
		// value is `code point`.”
		if ((0x00 <= codePoint && codePoint <= 0x7F) || (0xA0 <= codePoint && codePoint <= 0xFF)) {
			result[index] = codePoint;
			continue;
		}
		// “Let `pointer` be the index pointer for `code point` in index
		// single-byte.”
		if (INDEX_BY_CODE_POINT.has(codePoint)) {
			const pointer = INDEX_BY_CODE_POINT.get(codePoint);
			// “Return a byte whose value is `pointer + 0x80`.”
			result[index] = pointer + 0x80;
		} else {
			// “If `pointer` is `null`, replace with ¶
			result[index] = 0xB6;
		}
	}
	return result;
}

export function parseIP(ip: string) {
    // >>> 0 to force unsigned 32 bit integers
    return ip.split(".").map((x, i, _) => parseInt(x, 10) * (1 << (8 * (3 - i)))).reduce((a, b) => a + b) >>> 0;
}

export function unparseIP(ip: number) {
    return ((ip >>> 24) & 0xFF).toString() + "." +
           ((ip >>> 16) & 0xFF).toString() + "." +
           ((ip >>> 8 ) & 0xFF).toString() + "." +
           ((ip >>> 0 ) & 0xFF).toString();
}

// Count the number of bits set in a 32 bit integer
// https://graphics.stanford.edu/%7Eseander/bithacks.html#CountBitsSetParallel
export function countBits(x: number) {
    x = x - ((x >> 1) & 0x55555555);
    x = (x & 0x33333333) + ((x >> 2) & 0x33333333);
    x = ((x + (x >> 4) & 0xF0F0F0F) * 0x1010101) >> 24;
    return x;
}

/**
 * Parse IP address with optional CIDR notation (e.g., "192.168.1.100/24" or "2001:db8::1/64")
 * Returns {ip, prefix} or null if invalid
 */
export function parseCIDR(ipWithCidr: string): {ip: string, prefix: string} | null {
    const cidrMatch = ipWithCidr.match(/^(.+?)\/(\d+)$/);
    if (!cidrMatch) {
        return null;
    }

    const ip = cidrMatch[1];
    const prefixLen = parseInt(cidrMatch[2], 10);

    // Validate prefix length based on IP version
    const isIPv6 = ip.includes(':');
    if (isIPv6) {
        if (prefixLen < 0 || prefixLen > 128) {
            return null;
        }
        return {ip, prefix: '/' + prefixLen};
    } else {
        if (prefixLen < 0 || prefixLen > 32) {
            return null;
        }
        // Convert CIDR to subnet mask for IPv4
        const mask = prefixLen === 32 ? 0xFFFFFFFF : ~(0xFFFFFFFF >>> prefixLen);
        return {ip, prefix: unparseIP(mask >>> 0)};
    }
}

/**
 * Check if a string contains CIDR notation
 */
export function hasCIDR(ipString: string): boolean {
    return /^.+\/\d+$/.test(ipString);
}

export function downloadToFile(content: BlobPart, filename: string, contentType: string) {
    const a = document.createElement('a');
    const file = new Blob([content], {type: contentType});
    const url = URL.createObjectURL(file);

    if (is_native_median_app()) {
        Median.share.downloadFile({url: url});
    } else {
        a.href = url
        a.download = removeUnicodeHacks(filename);
        a.click();
    }

    URL.revokeObjectURL(a.href);
}

export function downloadToTimestampedFile(content: BlobPart, fileType: string, extension: string, contentType: string, timestamp?: Date) {
    if (timestamp === undefined) {
        timestamp = new Date();
    }

    let timestamp_str = iso8601ButLocal(timestamp).replace(/:/gi, "-").replace(/\./gi, "-");
    let name = API.get_unchecked('info/name')?.name ?? "unknown";
    let filename = name + "-" + fileType + "-" + timestamp_str + "." + extension;

    downloadToFile(content, filename, contentType);
}

function timestamp_to_date(timestamp: number, time_fmt: any) {
    let date_fmt: any = {year: 'numeric', month: '2-digit', day: '2-digit'};
    let fmt = Object.assign({}, date_fmt, time_fmt);

    let date = new Date(timestamp);
    let result = date.toLocaleString([], fmt);

    let date_result = date.toLocaleDateString([], date_fmt);
    let time_result = date.toLocaleTimeString([], time_fmt);

    // By default there is a comma between the date and time part of the string.
    // This comma (even if the whole date is marked as string for CSV) prevents office programs
    // to understand that this is a date.
    // Remove this (and only this) comma without assuming anything about the localized string.
    if (result == date_result + ", " + time_result) {
        return date_result + " " + time_result;
    }
    if (result == time_result + ", " + date_result) {
        return time_result + " " + date_result;
    }

    return result;
}

export function timestamp_min_to_date(timestamp_minutes: number, unsynced_string?: string) {
    if (unsynced_string !== undefined && timestamp_minutes == 0) {
        return unsynced_string;
    }

    return timestamp_to_date(timestamp_minutes * 60000, {hour: '2-digit', minute: '2-digit'});
}

export function timestamp_sec_to_date(timestamp_seconds: number, unsynced_string?: string) {
    if (unsynced_string !== undefined && timestamp_seconds == 0) {
        return unsynced_string;
    }

    return timestamp_to_date(timestamp_seconds * 1000, {hour: '2-digit', minute: '2-digit', second: '2-digit'});
}

type Transfer = () => void;

let transfer_pending: Transfer = null;
let transfer_queue_urgent: Transfer[] = [];
let transfer_queue_normal: Transfer[] = [];

function transfer_start() {
    if (transfer_queue_urgent.length > 0) {
        transfer_pending = transfer_queue_urgent.shift();
    }
    else if (transfer_queue_normal.length > 0) {
        transfer_pending = transfer_queue_normal.shift();
    }

    if (transfer_pending !== null) {
        transfer_pending();
    }
}

function transfer_schedule(transfer: Transfer, urgent: boolean) {
    (urgent ? transfer_queue_urgent : transfer_queue_normal).push(transfer);

    if (transfer_pending === null) {
        transfer_start();
    }
}

function transfer_done() {
    transfer_pending = null;

    transfer_start();
}

export function upload(url: string, data: Blob | ArrayBuffer, urgent: boolean, progress: (i: number) => void = i => {}, contentType?: string, timeout_ms: number = 10*1000) {
    progress(0);

    let error_message: string = null;

    if (remoteAccessMode) {
        url = path + (url.startsWith("/") ? "" : "/") + url;
    }

    return new Promise<void>((resolve, reject) => {
        let transfer = () => {
            try {
                const xhr = new XMLHttpRequest();
                xhr.upload.addEventListener("abort", e => error_message = error_message ?? __("util.upload_abort"));
                // https://bugs.chromium.org/p/chromium/issues/detail?id=118096#c5
                // "The details of errors of XHRs and Fetch API are not exposed to JavaScript for security reasons."
                // Web development just sucks.
                xhr.upload.addEventListener("error", e => error_message = error_message ?? __("util.upload_error"));
                xhr.upload.addEventListener("timeout", e => error_message = error_message ?? __("util.upload_timeout"));

                xhr.upload.addEventListener("progress", (event) => {
                    if (event.lengthComputable) {
                        progress(event.loaded / event.total);
                    }
                });

                xhr.addEventListener("abort", e => error_message = error_message ?? __("util.download_abort"));
                xhr.addEventListener("error", e => error_message = error_message ?? __("util.download_error"));
                xhr.addEventListener("timeout", e => error_message = error_message ?? __("util.download_timeout"));

                xhr.addEventListener("loadend", () => {
                    if (xhr.readyState === XMLHttpRequest.DONE) {
                        progress(1);

                        if (xhr.status === 200) {
                            transfer_done();
                            resolve();
                            return;
                        }
                    }

                    transfer_done();
                    reject(error_message ?? xhr);
                });

                xhr.open("POST", url, true);
                xhr.setRequestHeader("Accept-Language", get_active_language());
                if (remoteAccessMode)
                    xhr.setRequestHeader("X-Connection-Id", connection_id);

                xhr.timeout = timeout_ms;
                if (contentType)
                    xhr.setRequestHeader("Content-Type", contentType);
                xhr.send(data);
            }
            catch (e) {
                reject(e);
                transfer_done();
            }
        }

        transfer_schedule(transfer, urgent);
    });
}

export function download(url: string, urgent: boolean, timeout_ms: number = 10*1000) {
    return new Promise<Blob>((resolve, reject) => {
        let transfer = async () => {
            try {
                let abort = new AbortController();
                let timeout = window.setTimeout(() => abort.abort(), timeout_ms);

                let response = null;
                try {
                    if (remoteAccessMode) {
                        url = path + (url.startsWith("/") ? "" : "/") + url;
                    }
                    let headers: HeadersInit = {"Accept-Language": get_active_language()};
                    if (remoteAccessMode)
                        headers["X-Connection-Id"] = connection_id;

                    response = await fetch(url, {signal: abort.signal, headers: headers});
                } catch (e) {
                    window.clearTimeout(timeout);
                    throw new Error(e.name == "AbortError" ? __("util.download_timeout") : (__("util.download_error") + ": " + e.message));
                }

                if (!response.ok) {
                    const raw_text = await response.text();
                    throw new Error(`${response.status}(${response.statusText}) ${translate_backend_error(raw_text)}`)
                }

                let result = await response.blob();

                transfer_done();
                resolve(result);
            }
            catch (e) {
                transfer_done();
                reject(e);
            }
        }

        transfer_schedule(transfer, urgent);
    });
}

export function put(url: string, payload: any, urgent: boolean, timeout_ms: number = 10*1000) {
    return new Promise<Blob>((resolve, reject) => {
        let transfer = async () => {
            try {
                let abort = new AbortController();
                let timeout = window.setTimeout(() => abort.abort(), timeout_ms);

                let response = null;
                try {
                    if (remoteAccessMode) {
                        url = path + (url.startsWith("/") ? "" : "/") + url;
                    }

                    let headers: HeadersInit = {
                        "Accept-Language": get_active_language(),
                        "Content-Type": "application/json; charset=utf-8",
                    };

                    if (remoteAccessMode)
                        headers["X-Connection-Id"] = connection_id;

                    response = await fetch(url, {
                        signal: abort.signal,
                        method: "PUT",
                        credentials: 'same-origin',
                        headers: headers,
                        body: JSON.stringify(payload)})
                } catch (e) {
                    window.clearTimeout(timeout);
                    throw new Error(e.name == "AbortError" ? __("util.download_timeout") : (__("util.download_error") + ": " + e.message));
                }

                if (!response.ok) {
                    const raw_text = await response.text();
                    throw new Error(`${response.status}(${response.statusText}) ${translate_backend_error(raw_text)}`)
                }

                let result = await response.blob();

                transfer_done();
                resolve(result);
            }
            catch (e) {
                transfer_done();
                reject(e);
            }
        }

        transfer_schedule(transfer, urgent);
    });
}

export const async_modal_ref: RefObject<AsyncModal> = createRef();

// Translate a backend error response into a localized string.
//
// The backend may either return a raw error message or a translation key under
// the "remote_access.script.error." (or any other well-known) namespace. When
// a key is recognized the frontend substitutes it via the translation system.
// Some keys include additional context (e.g. a deserializer error message)
// after a newline separator; that detail is preserved so the user can see it.
export function translate_backend_error(text: string): string {
    if (!text) {
        return text;
    }

    // Look for a translation key prefix that the backend uses to send
    // localized error keys back to the frontend.
    const newline_idx = text.indexOf("\n");
    const key = newline_idx === -1 ? text : text.substring(0, newline_idx);
    const detail = newline_idx === -1 ? "" : text.substring(newline_idx + 1);

    // Only attempt translation for keys that look like dotted translation
    // keys (at least two segments). This avoids trying to translate plain
    // text that happens to contain a dot.
    if (!/^[a-z_][a-z0-9_]*(?:\.[a-z_][a-z0-9_]*)+$/.test(key)) {
        return text;
    }

    const raw = translate_raw(key);

    if (raw === undefined) {
        return text;
    }

    let message: string;
    if (typeof raw === 'function') {
        message = String(raw(detail));
    } else {
        message = String(raw);
    }

    if (detail && !message.includes(detail)) {
        return `${message} (${detail})`;
    }

    return message;
}

export function isInteger(x: number) {
    return !isNaN(x) && (x === (x | 0));
}

export function range<T extends number>(stopOrStart: T, stop?: T): T[] {
    if (stop === undefined) {
        stop = stopOrStart;
        stopOrStart = 0 as T;
    }

    if (!isInteger(stopOrStart))
        throw "util.range: stopOrStart was not an integer";

    if (!isInteger(stop))
        throw "util.range: stop was not an integer";

    const len = stop - stopOrStart;
    if (len <= 0)
        return [];

    return [...Array(len).keys()].map(i => i + stopOrStart) as T[];
}

export async function wait(t: number) {
    return new Promise(resolve => window.setTimeout(resolve, t));
}

// From https://stackoverflow.com/questions/49580725/is-it-possible-to-restrict-typescript-object-to-contain-only-properties-defined
// First, define a type that, when passed a union of keys, creates an object which
// cannot have those properties. I couldn't find a way to use this type directly,
// but it can be used with the below type.
type Impossible<K extends keyof any> = {
    [P in K]: never;
};
// The secret sauce! Provide it the type that contains only the properties you want,
// and then a type that extends that type, based on what the caller provided
// using generics.
export type NoExtraProperties<T, U extends T = T> = U & Impossible<Exclude<keyof U, keyof T>>;

export function clamp(min: number | undefined, x: number, max: number | undefined) {
    let result = x;
    if (max !== undefined)
        result = Math.min(max, result);
    if (min !== undefined)
        result = Math.max(min, result);
    return result;
}

export function leftPad(s: string | number, c: string | number, len: number) {
    s = s.toString();
    c = c.toString();
    while (s.length < len) {
        s = c + s;
    }
    return s.slice(-len);
}

export function hasValue(a: any): boolean
{
    return a !== null && a !== undefined;
}

export function isNonNullObject(a: any): boolean
{
    return typeof a === "object" && a !== null;
}

export function compareArrays(a: Array<any>, b: Array<any>): boolean
{
    return a.length === b.length && a.every((element, index) => element === b[index]);
}

export function joinNonEmpty(sep: string, lst: string[]) {
    return lst.filter(x => x) // remove empty slots
              .filter(x => x.length > 0)
              .join(sep);
}

export function get_updated_union<T extends object>(union: [number, T], update: Partial<T>): [number, T] {
    return [union[0], {...union[1], ...update}];
}

export function toIsoString(date: Date) {
    return date.getFullYear() +
        '-' + leftPad(date.getMonth() + 1, 0, 2) +
        '-' + leftPad(date.getDate(), 0, 2) +
        'T' + leftPad(date.getHours(), 0, 2) +
        ':' + leftPad(date.getMinutes(), 0, 2) +
        ':' + leftPad(date.getSeconds(), 0, 2);
}

export function rgbToHex(r: number, g: number, b: number, a?: number) {
    return '#' + leftPad(r.toString(16), '0', 2)
               + leftPad(g.toString(16), '0', 2)
               + leftPad(b.toString(16), '0', 2)
               + (a !== undefined ? leftPad(a.toString(16), '0', 2) : "");
}

export function hexToRgb(hex: string): {r: number, g: number, b: number, a?: number} {
    if (hex.startsWith("#"))
        hex = hex.slice(1);

    if (hex.length == 3) {
        return {
            r: parseInt(hex[0], 16),
            g: parseInt(hex[1], 16),
            b: parseInt(hex[2], 16)
        };
    }

    if (hex.length == 4) {
        return {
            r: parseInt(hex[0], 16),
            g: parseInt(hex[1], 16),
            b: parseInt(hex[2], 16),
            a: parseInt(hex[3], 16)
        };
    }

    if (hex.length == 6) {
        return {
            r: parseInt(hex.slice(0, 2), 16),
            g: parseInt(hex.slice(2, 4), 16),
            b: parseInt(hex.slice(4, 6), 16)
        };
    }

    if (hex.length == 8) {
        return {
            r: parseInt(hex.slice(0, 2), 16),
            g: parseInt(hex.slice(2, 4), 16),
            b: parseInt(hex.slice(4, 6), 16),
            a: parseInt(hex.slice(6, 8), 16)
        };
    }
    return {r: 0, g: 0, b: 0, a: 0};
}

// From https://axonflux.com/handy-rgb-to-hsl-and-rgb-to-hsv-color-model-c
/**
 * Converts an RGB color value to HSV. Conversion formula
 * adapted from http://en.wikipedia.org/wiki/HSV_color_space.
 * Assumes r, g, and b are contained in the set [0, 255] and
 * returns h, s, and v in the set [0, 1].
 *
 * @param   Number  r       The red color value
 * @param   Number  g       The green color value
 * @param   Number  b       The blue color value
 * @return  Array           The HSV representation
 */
export function rgbToHsv(r: number, g: number, b: number): [number, number, number]{
    r = r/255, g = g/255, b = b/255;
    var max = Math.max(r, g, b), min = Math.min(r, g, b);
    var h, s, v = max;

    var d = max - min;
    s = max == 0 ? 0 : d / max;

    if(max == min){
        h = 0; // achromatic
    }else{
        switch(max){
            case r: h = (g - b) / d + (g < b ? 6 : 0); break;
            case g: h = (b - r) / d + 2; break;
            case b: h = (r - g) / d + 4; break;
        }
        h /= 6;
    }

    return [h, s, v];
}

/**
 * Converts an HSV color value to RGB. Conversion formula
 * adapted from http://en.wikipedia.org/wiki/HSV_color_space.
 * Assumes h, s, and v are contained in the set [0, 1] and
 * returns r, g, and b in the set [0, 255].
 *
 * @param   Number  h       The hue
 * @param   Number  s       The saturation
 * @param   Number  v       The value
 * @return  Array           The RGB representation
 */
export function hsvToRgb(h: number, s: number, v: number): [number, number, number]{
    var r, g, b;

    var i = Math.floor(h * 6);
    var f = h * 6 - i;
    var p = v * (1 - s);
    var q = v * (1 - f * s);
    var t = v * (1 - (1 - f) * s);

    switch(i % 6){
        case 0: r = v, g = t, b = p; break;
        case 1: r = q, g = v, b = p; break;
        case 2: r = p, g = v, b = t; break;
        case 3: r = p, g = q, b = v; break;
        case 4: r = t, g = p, b = v; break;
        case 5: r = v, g = p, b = q; break;
    }

    return [Math.round(r * 255), Math.round(g * 255), Math.round(b * 255)];
}

export function blobToBase64(blob: Blob): Promise<string> {
    return new Promise((resolve, _) => {
        const reader = new FileReader();
        reader.onloadend = () => {
            const base64data = reader.result as string;
            const split = base64data.split('base64,')[1];
            resolve(split);
        };
        reader.readAsDataURL(blob);
    });
}

export function get_value_with_unit(value: number, unit: string, digits: number = 2, divisor: number = 1, value_not_ok: string = __("util.not_yet_known")) {
	if (isNaN(value)) {
		return value_not_ok;
	}

	return toLocaleFixed(value / divisor, digits) + " " + unit;
}

export function is_native_median_app(): boolean {
    // Put fake_native_median_app = true in developer console to
    // get native app behavior in normal browser

    if (
        // @ts-ignore
        globalThis.fake_native_median_app !== "undefined" &&
        // @ts-ignore
        globalThis.fake_native_median_app
    ) {
        return true;
    }

    return Median.isNativeApp();
}

export function is_date_today(date: Date): boolean {
    const today = new Date()

    return date.getDate() == today.getDate() &&
           date.getMonth() == today.getMonth() &&
           date.getFullYear() == today.getFullYear();
}

export function decodeBase58(encoded: string): Uint8Array {
    const ALPHABET = "123456789abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ";
    const BASE = 58;

    // Count leading '1' = zero bytes
    let leadingZeros = 0;
    for (let char of encoded) {
        if (char === '1') {
            leadingZeros++;
        } else {
            break;
        }
    }

    let decoded: number[] = [];
    for (let char of encoded.slice(leadingZeros)) {
        let index = ALPHABET.indexOf(char);
        if (index < 0) {
            throw new Error(`Invalid character '${char}' in Base58 string`);
        }
        let carry = index;
        for (let i = 0; i < decoded.length; i++) {
            carry += decoded[i] * BASE;
            decoded[i] = carry % 256;
            carry = Math.floor(carry / 256);
        }
        while (carry > 0) {
            decoded.push(carry % 256);
            carry = Math.floor(carry / 256);
        }
    }

    // Insert zero bytes at the front for each leading '1'
    while (leadingZeros-- > 0) {
        decoded.push(0);
    }

    decoded = decoded.reverse();
    return new Uint8Array(decoded);
}

function unsecuredCopyToClipboard(text: string) {
  const textArea = document.createElement("textarea");
  textArea.value = text;
  document.body.appendChild(textArea);
  textArea.focus();
  textArea.select();
  try {
    document.execCommand('copy');
  } catch (err) {
    console.error('Unable to copy to clipboard', err);
  }
  document.body.removeChild(textArea);
}

export function copyToClipboard(text: string) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).catch(() => unsecuredCopyToClipboard(text));
    } else {
        unsecuredCopyToClipboard(text);
    }
}

// Get chart colors from CSS variables for uplot.
// uplot does not automatically adapt to dark mode changes.
export function getChartColors() {
    const style = getComputedStyle(document.documentElement);
    return {
        axisStroke: style.getPropertyValue('--chart-axis-stroke').trim() || 'rgba(0, 0, 0, 0.1)',
        axisText: style.getPropertyValue('--chart-axis-text').trim() || 'black',
        gridStroke: style.getPropertyValue('--chart-grid-stroke').trim() || 'rgba(0, 0, 0, 0.1)',
    };
}

export function isDarkMode(): boolean {
    return document.documentElement.getAttribute('data-bs-theme') === 'dark';
}

export function is_central_management_enabled(): boolean {
    const cm_config = API.get_unchecked("charge_manager/config") as {enable_charge_manager?: boolean, enable_central_management?: boolean} | null;
    return API.hasModule("charge_manager") &&
        !!cm_config?.enable_charge_manager &&
        !!cm_config?.enable_central_management;
}
