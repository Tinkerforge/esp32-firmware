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

// Host replacement for the parts of TFNetwork that KebaClient and GenericTCPClientPoolConnector use.
// Names, values and callback ordering follow the real library. Differences:
// - tick() blocks up to REAL_RESPONSE_WAIT_MS of wall time for a response, so that time can be fast-forwarded.
// - Deadlines are measured with the virtual clock.
// - A connection is never shared between several users.
#pragma once

#include <deque>
#include <functional>
#include <memory>
#include <stdint.h>
#include <string>
#include <string.h>
#include <vector>

#include "TFTools/Micros.h"
#include "tools.h"

enum class TFGenericTCPClientConnectResult {
    InvalidArgument, NoFreePoolSlot, NoFreePoolShare, AlreadyConnected, AbortRequested, ResolveFailed,
    InvalidAddressType, SocketCreateFailed, SocketGetFlagsFailed, SocketSetFlagsFailed, SocketConnectFailed,
    SocketSelectFailed, SocketGetOptionFailed, SocketConnectAsyncFailed, Timeout, Connected,
};

enum class TFGenericTCPClientDisconnectResult { NotConnected, Disconnected };

enum class TFGenericTCPClientDisconnectReason {
    Requested, Forced, SocketSelectFailed, SocketReceiveFailed, SocketIoctlFailed, SocketSendFailed,
    DisconnectedByPeer, ProtocolError,
};

enum class TFGenericTCPClientConnectionStatus { Disconnected, InProgress, Connected };
enum class TFGenericTCPClientPoolShareLevel { Undefined, Primary, Secondary };
enum class TFModbusTCPByteOrder { Host, Network };

enum class TFModbusTCPFunctionCode : uint8_t {
    ReadHoldingRegisters = 3,
    WriteSingleRegister  = 6,
};

enum class TFModbusTCPClientTransactionResult {
    Success = 0,

    ModbusIllegalFunction                    = 0x01,
    ModbusIllegalDataAddress                 = 0x02,
    ModbusIllegalDataValue                   = 0x03,
    ModbusServerDeviceFailure                = 0x04,
    ModbusAcknowledge                        = 0x05,
    ModbusServerDeviceBusy                   = 0x06,
    ModbusMemoryParityError                  = 0x08,
    ModbusGatewayPathUnavailable             = 0x0A,
    ModbusGatewayTargetDeviceFailedToRespond = 0x0B,

    InvalidArgument = 256, Aborted, NoTransactionAvailable, NotConnected, DisconnectedByPeer, SendFailed, ReceiveFailed,
    Timeout, ResponseFrameShorterThanMinimum, ResponseFrameLongerThanMaximum, ResponseUnitIDMismatch,
    ResponseFunctionCodeMismatch, ResponseFunctionCodeNotSupported, ResponseByteCountMismatch,
    ResponseStartAddressMismatch, ResponseDataValueMismatch, ResponseDataCountMismatch, ResponseAndMaskMismatch,
    ResponseOrMaskMismatch, ResponseFrameLengthMismatch, ResponseExceptionCodeUnknown, ResponsePaddingBitsNotZero,
};

const char *get_tf_generic_tcp_client_connect_result_name(TFGenericTCPClientConnectResult result);
const char *get_tf_generic_tcp_client_disconnect_reason_name(TFGenericTCPClientDisconnectReason reason);
const char *get_tf_modbus_tcp_client_transaction_result_name(TFModbusTCPClientTransactionResult result);

class TFGenericTCPSharedClient;

typedef std::function<void(TFModbusTCPClientTransactionResult result, const char *error_message)> TFModbusTCPClientTransactionCallback;
typedef std::function<void(TFGenericTCPClientConnectResult result, int error_number, TFGenericTCPSharedClient *shared_client, TFGenericTCPClientPoolShareLevel share_level)> TFGenericTCPClientPoolConnectCallback;
typedef std::function<void(TFGenericTCPClientDisconnectReason reason, int error_number, TFGenericTCPSharedClient *shared_client, TFGenericTCPClientPoolShareLevel share_level)> TFGenericTCPClientPoolDisconnectCallback;

// One request as seen by the test.
struct ShimRequest {
    micros_t sent_at;
    uint8_t function_code;
    uint16_t address;
    uint16_t value; // Register count for reads
    bool done;
    TFModbusTCPClientTransactionResult result;
};

// Applied to requests of the given address (-1: all) while count > 0.
struct ShimFault {
    int address;
    uint32_t count;
    bool drop_response;                        // The server handles the request, but the response gets lost.
    TFModbusTCPClientTransactionResult result; // Otherwise: Report this without asking the server.
};

struct ShimControl {
    std::vector<ShimRequest> requests;
    std::vector<ShimFault> faults;
    uint32_t reentrancy_violations = 0; // The real library aborts in this case.
    uint32_t forced_releases = 0;
    uint32_t connects = 0;
};

extern ShimControl shim;

class ShimConnection
{
public:
    ShimConnection(const char *host_, uint16_t port_) : host(host_), port(port_) {}
    ~ShimConnection();

    void transact(uint8_t unit_id, TFModbusTCPFunctionCode function_code, uint16_t start_address, uint16_t data_count,
                  void *buffer, micros_t timeout, TFModbusTCPClientTransactionCallback &&callback);

    struct Transaction {
        uint8_t unit_id;
        TFModbusTCPFunctionCode function_code;
        uint16_t start_address;
        uint16_t data_count;
        uint16_t *buffer;
        micros_t timeout;
        TFModbusTCPClientTransactionCallback callback;
        micros_t deadline;
        uint16_t transaction_id;
        bool drop_response;
        bool waited;
        size_t request_index;
    };

    int connect_socket(); // Returns errno, 0 on success
    void close_socket();
    void abort_transactions();
    void finish(TFModbusTCPClientTransactionResult result, const char *error_message);
    void send_next();     // Might leave send_errno != 0
    int receive();        // Returns 1: again, 0: nothing to do, -1: closed by peer, -2: error
    void handle_frame();

    std::string host;
    uint16_t port;
    int fd = -1;
    int send_errno = 0;
    std::deque<Transaction> scheduled;
    std::unique_ptr<Transaction> pending;
    std::vector<uint8_t> frame;
    uint16_t next_transaction_id = 1;
};

class TFGenericTCPSharedClient
{
public:
    TFGenericTCPSharedClient(ShimConnection *connection_) : connection(connection_) {}
    virtual ~TFGenericTCPSharedClient() {}

    TFGenericTCPClientConnectionStatus get_connection_status() const
    {
        return connection->fd >= 0 ? TFGenericTCPClientConnectionStatus::Connected : TFGenericTCPClientConnectionStatus::InProgress;
    }

protected:
    ShimConnection *connection;
};

class TFModbusTCPSharedClient final : public TFGenericTCPSharedClient
{
public:
    using TFGenericTCPSharedClient::TFGenericTCPSharedClient;

    void transact(uint8_t unit_id, TFModbusTCPFunctionCode function_code, uint16_t start_address, uint16_t data_count,
                  void *buffer, micros_t timeout, TFModbusTCPClientTransactionCallback &&callback)
    {
        connection->transact(unit_id, function_code, start_address, data_count, buffer, timeout, std::move(callback));
    }
};

class TFGenericTCPClientPool
{
public:
    void acquire(const char *host, uint16_t port, TFGenericTCPSharedClient **shared_client_ptr,
                 TFGenericTCPClientPoolConnectCallback &&connect_callback,
                 TFGenericTCPClientPoolDisconnectCallback &&disconnect_callback);
    TFGenericTCPClientDisconnectResult release(TFGenericTCPSharedClient *shared_client, bool force_disconnect = false);
    void tick();

private:
    struct Slot {
        std::unique_ptr<ShimConnection> connection;
        std::unique_ptr<TFGenericTCPSharedClient> shared_client;
        TFGenericTCPClientPoolConnectCallback connect_callback;
        TFGenericTCPClientPoolDisconnectCallback disconnect_callback;
        bool delete_pending = false;
    };

    void tick_slot(Slot *slot);
    void disconnect_slot(Slot *slot, TFGenericTCPClientDisconnectReason reason, int error_number);

    std::vector<std::unique_ptr<Slot>> slots;
    bool busy = false;
};

class TFModbusTCPClientPool : public TFGenericTCPClientPool
{
};
