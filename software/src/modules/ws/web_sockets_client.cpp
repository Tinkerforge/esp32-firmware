/* esp32-firmware
 * Copyright (C) 2025 Mattias Schäffersmann <mattias@tinkerforge.com>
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

#include "generated/module_dependencies.h"
#include "web_sockets.h"
#include "web_sockets_client.h"

#include "event_log_prefix.h"

#ifdef DEBUG_FS_ENABLE
#include <freertos/task.h>
#endif

#include "gcc_warnings.h"

WebSocketsClient::WebSocketsClient(int fd_, WebSockets *ws_) : fd(fd_), ws(ws_)
{
    logger.tracefln(server.get_trace_buffer_index(), "WSC %p fd %i", static_cast<void *>(this), fd);
}

WebSocketsClient::~WebSocketsClient()
{
    logger.tracefln(server.get_trace_buffer_index(), "~WSC %p fd %i", static_cast<void *>(this), fd);

    if (ctx != nullptr) {
        free(ctx);
        ctx = nullptr;
    }
}

bool WebSocketsClient::send_async(char *payload, size_t payload_len, httpd_ws_type_t ws_type)
{
    return ws->sendToClient(payload, payload_len, fd, ws_type);
}

bool WebSocketsClient::sendOwned_async(char *payload, size_t payload_len, httpd_ws_type_t ws_type)
{
    return ws->sendToClientOwned(payload, payload_len, fd, ws_type);
}

bool WebSocketsClient::sendOwnedNoFreeBlocking_HTTPThread(char *payload, size_t payload_len, httpd_ws_type_t ws_type, Frag frag)
{
#ifdef DEBUG_FS_ENABLE
    const char *task_name = pcTaskGetName(nullptr);

    if (strcmp(task_name, "httpd") != 0) {
        esp_system_abort("sendOwnedNoFreeBlocking_HTTPThread can only be called from the HTTP thread");
    }
#endif

    /* See https://datatracker.ietf.org/doc/html/rfc6455#section-5.4
     * T - passed frame type
     * C - HTTPD_WS_TYPE_CONTINUE
     * Frag::       No  First   Inter   Last
     * final        1   0       0       1
     * fragmented   0   1       1       1
     * type         T   T       C       C
     */
    httpd_ws_frame ws_pkt = {
        .final      = frag == Frag::No || frag == Frag::Last,
        .fragmented = frag != Frag::No,
        .type       = (frag == Frag::No || frag == Frag::First) ? ws_type : HTTPD_WS_TYPE_CONTINUE,
        .payload    = reinterpret_cast<uint8_t *>(payload),
        .len        = payload_len,
    };

    return ws->send_ws_item_direct(fd, &ws_pkt);
}

/* Currently unused.
void WebSocketsClient::close_async()
{
    logger.tracefln(server.get_trace_buffer_index(), "WSC %p close async fd %i", static_cast<void *>(this), fd);
    ws->keepAliveCloseDead_async(fd);
}
*/

void WebSocketsClient::close_HTTPThread()
{
#ifdef DEBUG_FS_ENABLE
    const char *task_name = pcTaskGetName(nullptr);

    if (strcmp(task_name, "httpd") != 0) {
        esp_system_abort("close_HTTPThread can only be called from the HTTP thread");
    }
#endif

    logger.tracefln(server.get_trace_buffer_index(), "WSC %p close httpd fd %i", static_cast<void *>(this), fd);
    ws->keepAliveCloseDead_HTTPThread(fd);
}

void *WebSocketsClient::setCtx(void *ctx_)
{
    void *old_ctx = ctx;
    ctx = ctx_;
    return old_ctx;
}
