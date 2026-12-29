/* esp32-firmware
 * Copyright (C) 2026 Jan Knieling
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

#include "tf_network_shim.h"

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

#include "generated/module_dependencies.h"

static constexpr int REAL_RESPONSE_WAIT_MS = 500;

TaskScheduler task_scheduler;
EventLog logger;
ShimControl shim;

// --- task scheduler ---

uint64_t TaskScheduler::add(std::function<void()> &&fn, micros_t first_delay, micros_t delay, bool once)
{
    tasks.push_back({++last_id, now_us() + first_delay, delay, once, std::move(fn)});
    return last_id;
}

void TaskScheduler::cancel(uint64_t task_id)
{
    if (task_id == 0) {
        return;
    }

    if (task_id == current_id) {
        current_cancelled = true;
        return;
    }

    std::erase_if(tasks, [task_id](const Task &task) {return task.id == task_id;});
}

void TaskScheduler::run()
{
    while (true) {
        auto it = std::min_element(tasks.begin(), tasks.end(), [](const Task &a, const Task &b) {return a.deadline < b.deadline;});

        if (it == tasks.end() || !deadline_elapsed(it->deadline)) {
            return;
        }

        Task task = std::move(*it);
        tasks.erase(it);

        current_id = task.id;
        current_cancelled = false;
        task.fn();
        current_id = 0;

        if (!task.once && !current_cancelled) {
            task.deadline = now_us() + task.delay;
            tasks.push_back(std::move(task));
        }
    }
}

// --- names ---

const char *get_tf_generic_tcp_client_connect_result_name(TFGenericTCPClientConnectResult result)
{
    switch (result) {
        case TFGenericTCPClientConnectResult::Connected:                return "Connected";
        case TFGenericTCPClientConnectResult::AbortRequested:           return "AbortRequested";
        case TFGenericTCPClientConnectResult::SocketConnectAsyncFailed: return "SocketConnectAsyncFailed";
        default:                                                        return "<other connect result>";
    }
}

const char *get_tf_generic_tcp_client_disconnect_reason_name(TFGenericTCPClientDisconnectReason reason)
{
    switch (reason) {
        case TFGenericTCPClientDisconnectReason::Requested:           return "Requested";
        case TFGenericTCPClientDisconnectReason::SocketReceiveFailed: return "SocketReceiveFailed";
        case TFGenericTCPClientDisconnectReason::SocketSendFailed:    return "SocketSendFailed";
        case TFGenericTCPClientDisconnectReason::DisconnectedByPeer:  return "DisconnectedByPeer";
        case TFGenericTCPClientDisconnectReason::ProtocolError:       return "ProtocolError";
        default:                                                      return "<other disconnect reason>";
    }
}

const char *get_tf_modbus_tcp_client_transaction_result_name(TFModbusTCPClientTransactionResult result)
{
    switch (result) {
        case TFModbusTCPClientTransactionResult::Success:                   return "Success";
        case TFModbusTCPClientTransactionResult::ModbusIllegalFunction:     return "ModbusIllegalFunction";
        case TFModbusTCPClientTransactionResult::ModbusIllegalDataAddress:  return "ModbusIllegalDataAddress";
        case TFModbusTCPClientTransactionResult::ModbusIllegalDataValue:    return "ModbusIllegalDataValue";
        case TFModbusTCPClientTransactionResult::ModbusServerDeviceFailure: return "ModbusServerDeviceFailure";
        case TFModbusTCPClientTransactionResult::ModbusServerDeviceBusy:    return "ModbusServerDeviceBusy";
        case TFModbusTCPClientTransactionResult::Aborted:                   return "Aborted";
        case TFModbusTCPClientTransactionResult::SendFailed:                return "SendFailed";
        case TFModbusTCPClientTransactionResult::Timeout:                   return "Timeout";
        default:                                                            return "<other transaction result>";
    }
}

// --- connection ---

ShimConnection::~ShimConnection()
{
    close_socket();
}

int ShimConnection::connect_socket()
{
    int new_fd = socket(AF_INET, SOCK_STREAM, 0);

    if (new_fd < 0) {
        return errno;
    }

    sockaddr_in addr = {};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    inet_pton(AF_INET, host.c_str(), &addr.sin_addr);

    // Localhost only: This either succeeds or is refused immediately.
    if (::connect(new_fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) < 0) {
        int saved_errno = errno;
        ::close(new_fd);
        return saved_errno;
    }

    int one = 1;
    setsockopt(new_fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
    setsockopt(new_fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
    fcntl(new_fd, F_SETFL, fcntl(new_fd, F_GETFL, 0) | O_NONBLOCK);
    fcntl(new_fd, F_SETFD, FD_CLOEXEC);

    fd = new_fd;
    ++shim.connects;
    return 0;
}

void ShimConnection::close_socket()
{
    if (fd >= 0) {
        ::close(fd);
        fd = -1;
    }

    frame.clear();
}

void ShimConnection::transact(uint8_t unit_id, TFModbusTCPFunctionCode function_code, uint16_t start_address, uint16_t data_count,
                              void *buffer, micros_t timeout, TFModbusTCPClientTransactionCallback &&callback)
{
    // Like the real library: Synchronous callback only if the transaction can't be queued at all.
    if (fd < 0) {
        callback(TFModbusTCPClientTransactionResult::NotConnected, nullptr);
        return;
    }

    scheduled.push_back({unit_id, function_code, start_address, data_count, static_cast<uint16_t *>(buffer), timeout,
                         std::move(callback), 0_us, 0, false, false, 0});
}

void ShimConnection::finish(TFModbusTCPClientTransactionResult result, const char *error_message)
{
    if (pending == nullptr) {
        return;
    }

    std::unique_ptr<Transaction> transaction = std::move(pending);
    ShimRequest &request = shim.requests[transaction->request_index];
    request.done = true;
    request.result = result;

    transaction->callback(result, error_message);
}

void ShimConnection::abort_transactions()
{
    finish(TFModbusTCPClientTransactionResult::Aborted, "Connection got closed");

    std::deque<Transaction> aborted = std::move(scheduled);
    scheduled.clear();

    for (Transaction &transaction : aborted) {
        transaction.callback(TFModbusTCPClientTransactionResult::Aborted, "Connection got closed");
    }
}

void ShimConnection::send_next()
{
    if (pending != nullptr && deadline_elapsed(pending->deadline)) {
        finish(TFModbusTCPClientTransactionResult::Timeout, "Shim timeout");
    }

    if (pending != nullptr || scheduled.empty()) {
        return;
    }

    pending = std::make_unique<Transaction>(std::move(scheduled.front()));
    scheduled.pop_front();
    pending->deadline = calculate_deadline(pending->timeout);
    pending->transaction_id = next_transaction_id++;

    const bool write = pending->function_code == TFModbusTCPFunctionCode::WriteSingleRegister;
    const uint16_t argument = write ? pending->buffer[0] : pending->data_count;

    pending->request_index = shim.requests.size();
    shim.requests.push_back({now_us(), static_cast<uint8_t>(pending->function_code), pending->start_address, argument,
                             false, TFModbusTCPClientTransactionResult::Success});

    for (ShimFault &fault : shim.faults) {
        if (fault.count == 0 || (fault.address >= 0 && fault.address != pending->start_address)) {
            continue;
        }

        --fault.count;

        if (!fault.drop_response) {
            finish(fault.result, "Injected by shim");
            return;
        }

        pending->drop_response = true;
        break;
    }

    const uint8_t request[12] = {
        static_cast<uint8_t>(pending->transaction_id >> 8), static_cast<uint8_t>(pending->transaction_id),
        0, 0, 0, 6,
        pending->unit_id, static_cast<uint8_t>(pending->function_code),
        static_cast<uint8_t>(pending->start_address >> 8), static_cast<uint8_t>(pending->start_address),
        static_cast<uint8_t>(argument >> 8), static_cast<uint8_t>(argument),
    };

    if (::send(fd, request, sizeof(request), 0) != static_cast<ssize_t>(sizeof(request))) {
        send_errno = errno;
        finish(TFModbusTCPClientTransactionResult::SendFailed, strerror(send_errno));
    }
}

int ShimConnection::receive()
{
    int wait_ms = 0;

    // Block only once per transaction, so that a server that hangs does not stall every step.
    if (pending != nullptr && !pending->waited) {
        wait_ms = REAL_RESPONSE_WAIT_MS;
    }

    pollfd pfd = {fd, POLLIN, 0};

    if (poll(&pfd, 1, wait_ms) <= 0) {
        if (pending != nullptr) {
            pending->waited = true;
        }

        return 0;
    }

    const size_t needed = frame.size() < 6 ? 6 - frame.size() : 6u + frame[4] * 256u + frame[5] - frame.size();
    uint8_t buffer[300];
    const ssize_t received = ::recv(fd, buffer, std::min(needed, sizeof(buffer)), 0);

    if (received == 0) {
        return -1;
    }

    if (received < 0) {
        return errno == EAGAIN ? 0 : -2;
    }

    frame.insert(frame.end(), buffer, buffer + received);

    if (frame.size() > 6 && frame.size() == 6u + frame[4] * 256u + frame[5]) {
        handle_frame();
        frame.clear();
    }

    return 1;
}

void ShimConnection::handle_frame()
{
    typedef TFModbusTCPClientTransactionResult Result;

    // Late responses are discarded, like in the real library.
    if (pending == nullptr || frame.size() < 9 || frame[0] * 256 + frame[1] != pending->transaction_id) {
        return;
    }

    if (pending->drop_response) {
        pending->waited = true;
        return;
    }

    const uint8_t function_code = static_cast<uint8_t>(pending->function_code);

    if (frame[6] != pending->unit_id) {
        finish(Result::ResponseUnitIDMismatch, "");
    }
    else if (frame[7] == (function_code | 0x80)) {
        const uint8_t code = frame[8];
        const bool known = (code >= 1 && code <= 6) || code == 8 || code == 0x0A || code == 0x0B;

        finish(known ? static_cast<Result>(code) : Result::ResponseExceptionCodeUnknown, nullptr);
    }
    else if (frame[7] != function_code) {
        finish(Result::ResponseFunctionCodeMismatch, "");
    }
    else if (pending->function_code == TFModbusTCPFunctionCode::ReadHoldingRegisters) {
        if (frame.size() != 9u + pending->data_count * 2u || frame[8] != pending->data_count * 2) {
            finish(Result::ResponseByteCountMismatch, "");
            return;
        }

        for (size_t i = 0; i < pending->data_count; ++i) {
            pending->buffer[i] = static_cast<uint16_t>(frame[9 + i * 2] * 256 + frame[10 + i * 2]);
        }

        finish(Result::Success, nullptr);
    }
    else if (frame.size() != 12) {
        finish(Result::ResponseFrameLengthMismatch, "");
    }
    else if (frame[8] * 256 + frame[9] != pending->start_address) {
        finish(Result::ResponseStartAddressMismatch, "");
    }
    else if (frame[10] * 256 + frame[11] != pending->buffer[0]) {
        finish(Result::ResponseDataValueMismatch, "");
    }
    else {
        finish(Result::Success, nullptr);
    }
}

// --- pool ---

void TFGenericTCPClientPool::acquire(const char *host, uint16_t port, TFGenericTCPSharedClient **shared_client_ptr,
                                     TFGenericTCPClientPoolConnectCallback &&connect_callback,
                                     TFGenericTCPClientPoolDisconnectCallback &&disconnect_callback)
{
    if (busy) {
        ++shim.reentrancy_violations;
    }

    auto slot = std::make_unique<Slot>();
    slot->connection = std::make_unique<ShimConnection>(host, port);
    slot->shared_client = std::make_unique<TFModbusTCPSharedClient>(slot->connection.get());
    slot->connect_callback = std::move(connect_callback);
    slot->disconnect_callback = std::move(disconnect_callback);

    *shared_client_ptr = slot->shared_client.get();
    slots.push_back(std::move(slot));
}

TFGenericTCPClientDisconnectResult TFGenericTCPClientPool::release(TFGenericTCPSharedClient *shared_client, bool force_disconnect)
{
    if (busy) {
        ++shim.reentrancy_violations;
    }

    if (force_disconnect) {
        ++shim.forced_releases;
    }

    for (auto &slot : slots) {
        if (slot->delete_pending || slot->shared_client.get() != shared_client) {
            continue;
        }

        slot->delete_pending = true;

        // Order of the real library if the user disconnects: First the disconnect callback,
        // then the connection is closed, which aborts the pending transactions.
        if (slot->connection->fd < 0) {
            slot->connect_callback(TFGenericTCPClientConnectResult::AbortRequested, -1, nullptr, TFGenericTCPClientPoolShareLevel::Primary);
        }
        else {
            slot->disconnect_callback(TFGenericTCPClientDisconnectReason::Requested, -1, shared_client, TFGenericTCPClientPoolShareLevel::Primary);
        }

        slot->connection->close_socket();
        slot->connection->abort_transactions();

        return TFGenericTCPClientDisconnectResult::Disconnected;
    }

    return TFGenericTCPClientDisconnectResult::NotConnected;
}

void TFGenericTCPClientPool::disconnect_slot(Slot *slot, TFGenericTCPClientDisconnectReason reason, int error_number)
{
    // Order of the real library if the peer disconnects: The other way around.
    slot->connection->close_socket();
    slot->connection->abort_transactions();
    slot->delete_pending = true;
    slot->disconnect_callback(reason, error_number, slot->shared_client.get(), TFGenericTCPClientPoolShareLevel::Primary);
}

void TFGenericTCPClientPool::tick_slot(Slot *slot)
{
    ShimConnection *connection = slot->connection.get();

    if (connection->fd < 0) {
        const int error_number = connection->connect_socket();

        if (error_number != 0) {
            slot->delete_pending = true;
            slot->connect_callback(TFGenericTCPClientConnectResult::SocketConnectAsyncFailed, error_number, nullptr, TFGenericTCPClientPoolShareLevel::Primary);
        }
        else {
            slot->connect_callback(TFGenericTCPClientConnectResult::Connected, -1, slot->shared_client.get(), TFGenericTCPClientPoolShareLevel::Primary);
        }

        return;
    }

    connection->send_next();

    if (connection->send_errno != 0) {
        disconnect_slot(slot, TFGenericTCPClientDisconnectReason::SocketSendFailed, connection->send_errno);
        return;
    }

    int result;

    do {
        result = connection->receive();
    } while (result > 0);

    if (result == -1) {
        disconnect_slot(slot, TFGenericTCPClientDisconnectReason::DisconnectedByPeer, -1);
    }
    else if (result == -2) {
        disconnect_slot(slot, TFGenericTCPClientDisconnectReason::SocketReceiveFailed, errno);
    }
}

void TFGenericTCPClientPool::tick()
{
    std::erase_if(slots, [](const std::unique_ptr<Slot> &slot) {return slot->delete_pending;});

    busy = true;

    for (size_t i = 0; i < slots.size(); ++i) {
        tick_slot(slots[i].get());
    }

    busy = false;
}
