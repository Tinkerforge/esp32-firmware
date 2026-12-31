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

import * as util from "../../ts/util";
import * as API from "../../ts/api";
import { h, Fragment } from "preact";
import { translate_unchecked, __ } from "../../ts/translation";
import { ConfigComponent } from "../../ts/components/config_component";
import { FormRow } from "../../ts/components/form_row";
import { InputText } from "../../ts/components/input_text";
import { InputHost } from "../../ts/components/input_host";
import { InputNumber } from "../../ts/components/input_number";
import { InputSelect } from "../../ts/components/input_select";
import { OutputFloat } from "../../ts/components/output_float";
import { SubPage } from "../../ts/components/sub_page";
import { Table } from "../../ts/components/table";
import { CollapsedSection } from "../../ts/components/collapsed_section";
import { NavbarItem } from "../../ts/components/navbar_item";
import { Badge, Card } from "react-bootstrap";
import { Server } from "react-feather";
import { CMModbusTCPChargerType } from "./generated/cm_modbus_tcp_charger_type.enum";

const MAX_CHARGERS = 4; // cm_modbus_tcp_max_chargers in the backend module.ini
const FAILSAFE_TIMEOUT_MIN_S = 15;
const FAILSAFE_TIMEOUT_MAX_S = 600;

type ChargerConfig = API.getType["cm_modbus_tcp/config"]["chargers"][0];
type ChargerState = API.getType["cm_modbus_tcp/state"]["chargers"][0];

interface CMModbusTCPState {
    addCharger: ChargerConfig;
    editCharger: ChargerConfig;
    live: API.getType["cm_modbus_tcp/state"];
}

export function CMModbusTCPNavbar() {
    return <NavbarItem name="cm_modbus_tcp" module="cm_modbus_tcp" title={__("cm_modbus_tcp.navbar.cm_modbus_tcp")} symbol={<Server />} />;
}

function new_charger(): ChargerConfig {
    return {
        name: "",
        host: "",
        port: 502,
        device_address: 255,
        type: CMModbusTCPChargerType.KEBAP30,
        failsafe_timeout: 60,
        failsafe_current: 0,
    };
}

function type_name(type: CMModbusTCPChargerType) {
    return type == CMModbusTCPChargerType.KEBAP40 ? __("cm_modbus_tcp.content.type_keba_p40") : __("cm_modbus_tcp.content.type_keba_p30");
}

function translate_value(prefix: string, value: number) {
    const key = `cm_modbus_tcp.status.${prefix}_${value}`;
    const text = translate_unchecked(key);

    // Also show values that are not documented by the manufacturer.
    return text && text != key ? `${text} (${value})` : `${__("cm_modbus_tcp.status.unknown")} (${value})`;
}

function ChargerStatusCard(props: {name: string, charger: ChargerState}) {
    const c = props.charger;

    const [variant, connection] = !c.connected ? ["danger", __("cm_modbus_tcp.status.not_connected")]
                                : !c.valid     ? ["warning", __("cm_modbus_tcp.status.data_outdated")]
                                               : ["success", __("cm_modbus_tcp.status.connected")];

    const text = (label: string, value: string) =>
        <FormRow label={label}>
            <InputText value={value} />
        </FormRow>;

    const float = (label: string, value: number, digits: 0 | 1 | 2 | 3, unit: string) =>
        <FormRow label={label}>
            <OutputFloat value={value} digits={digits} scale={0} unit={unit} />
        </FormRow>;

    const phase_values = (label: string, values: number[], digits: 0 | 1 | 2 | 3, unit: string) =>
        <FormRow label={label}>
            <div class="row g-2">
                {[0, 1, 2].map(i => <div class="col-md-4"><OutputFloat value={values[i]} digits={digits} scale={0} unit={unit} /></div>)}
            </div>
        </FormRow>;

    const current = (ma: number) => `${util.toLocaleFixed(ma / 1000, 3)} A`;

    return <Card className="mb-3">
        <Card.Header className="d-flex justify-content-between align-items-center">
            <h5 class="mb-0 text-break">{props.name}</h5>
            <Badge bg={variant}>{connection}</Badge>
        </Card.Header>
        <Card.Body className="pb-0">
            {/* last_update is 0 until the first complete read: there are no values to show yet. */}
            {c.last_update == 0 ? <p class="text-muted">{__("cm_modbus_tcp.status.no_data")}</p> : <>
                {text(__("cm_modbus_tcp.status.charger_state"), translate_value("charger_state", c.charger_state))}
                {float(__("cm_modbus_tcp.status.power"), c.power / 1000, 3, "kW")}
                {float(__("cm_modbus_tcp.status.energy_session"), c.energy_session, 3, "kWh")}
                {float(__("cm_modbus_tcp.status.energy_total"), c.energy_total, 3, "kWh")}
                {phase_values(__("cm_modbus_tcp.status.currents"), c.currents, 3, "A")}
                {phase_values(__("cm_modbus_tcp.status.voltages"), c.voltages, 0, "V")}
            </>}
            <CollapsedSection heading={__("cm_modbus_tcp.status.details")}>
                {c.last_update == 0 ? undefined : <>
                    {float(__("cm_modbus_tcp.status.power_factor"), c.power_factor, 3, "")}
                    {text(__("cm_modbus_tcp.status.charging_state"), translate_value("charging_state", c.charging_state))}
                    {text(__("cm_modbus_tcp.status.cable_state"), translate_value("cable_state", c.cable_state))}
                    {text(__("cm_modbus_tcp.status.error_code"), "0x" + c.error_code.toString(16).toUpperCase())}
                    {text(__("cm_modbus_tcp.status.rfid"), c.rfid || "-")}
                    {text(__("cm_modbus_tcp.status.max_current"), current(c.max_current))}
                    {text(__("cm_modbus_tcp.status.max_supported_current"), current(c.max_supported_current))}
                    {text(__("cm_modbus_tcp.status.phases"), `${c.phases} (${c.phase_switch_supported ? __("cm_modbus_tcp.status.phase_switch_available") : __("cm_modbus_tcp.status.phase_switch_unavailable")})`)}
                    {text(__("cm_modbus_tcp.status.failsafe"), c.failsafe_timeout == 0
                        ? __("cm_modbus_tcp.status.failsafe_inactive")
                        : __("cm_modbus_tcp.status.failsafe_active")(current(c.failsafe_current), c.failsafe_timeout))}
                    {text(__("cm_modbus_tcp.status.serial"), c.serial.toString())}
                    {text(__("cm_modbus_tcp.status.product"), c.product.toString())}
                    {text(__("cm_modbus_tcp.status.firmware"), c.firmware)}
                </>}
                {text(__("cm_modbus_tcp.status.controlled"), c.controlled
                    ? __("cm_modbus_tcp.status.controlled_yes")(current(c.requested_current))
                    : __("cm_modbus_tcp.status.controlled_no"))}
                {text(__("cm_modbus_tcp.status.read_errors"), c.read_errors.toString())}
                {text(__("cm_modbus_tcp.status.write_errors"), c.write_errors.toString())}
            </CollapsedSection>
        </Card.Body>
    </Card>;
}

export class CMModbusTCP extends ConfigComponent<"cm_modbus_tcp/config", {}, CMModbusTCPState> {
    constructor() {
        super("cm_modbus_tcp/config",
              () => __("cm_modbus_tcp.script.save_failed"),
              () => __("cm_modbus_tcp.script.reboot_content_changed"), {
                  addCharger: new_charger(),
                  editCharger: new_charger(),
              });

        util.addApiEventListener("cm_modbus_tcp/state", () => {
            this.setState({live: API.get("cm_modbus_tcp/state")});
        });
    }

    is_duplicate(charger: ChargerConfig, index: number) {
        return this.state.chargers.some((other, i) => i != index
                                                      && other.host.toLowerCase() == charger.host.toLowerCase()
                                                      && other.port == charger.port);
    }

    charger_inputs(charger: ChargerConfig, index: number, update: (val: Partial<ChargerConfig>) => void) {
        const duplicate = this.is_duplicate(charger, index);

        return [<>
            <FormRow label={__("cm_modbus_tcp.content.name")}>
                <InputText value={charger.name}
                    onValue={(v) => update({name: v})}
                    maxLength={32}
                    required />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.host")}>
                <InputHost value={charger.host}
                    onValue={(v) => update({host: v})}
                    maxLength={64}
                    required
                    class={duplicate ? "is-invalid" : ""}
                    invalidFeedback={duplicate ? __("cm_modbus_tcp.content.host_exists") : undefined} />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.port")} label_muted={__("cm_modbus_tcp.content.port_muted")}>
                <InputNumber value={charger.port}
                    onValue={(v) => update({port: v})}
                    min={1}
                    max={65535}
                    required />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.device_address")} label_muted={__("cm_modbus_tcp.content.device_address_muted")}>
                <InputNumber value={charger.device_address}
                    onValue={(v) => update({device_address: v})}
                    min={0}
                    max={255}
                    required />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.type")}>
                <InputSelect
                    items={[
                        [CMModbusTCPChargerType.KEBAP30.toString(), type_name(CMModbusTCPChargerType.KEBAP30)],
                        [CMModbusTCPChargerType.KEBAP40.toString(), type_name(CMModbusTCPChargerType.KEBAP40)],
                    ]}
                    value={charger.type.toString()}
                    onValue={(v) => update({type: parseInt(v)})} />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.failsafe_timeout")} label_muted={__("cm_modbus_tcp.content.failsafe_timeout_muted")} help={__("cm_modbus_tcp.content.failsafe_help")}>
                <InputNumber value={charger.failsafe_timeout}
                    onValue={(v) => update({failsafe_timeout: v})}
                    unit="s"
                    // 0 is allowed, but 1 to 4 seconds are not.
                    min={charger.failsafe_timeout == 0 ? 0 : FAILSAFE_TIMEOUT_MIN_S}
                    max={FAILSAFE_TIMEOUT_MAX_S}
                    required />
            </FormRow>
            <FormRow label={__("cm_modbus_tcp.content.failsafe_current")}>
                <InputSelect
                    items={[0, ...Array.from({length: 32 - 6 + 1}, (_, i) => i + 6)].map(a => [(a * 1000).toString(), `${a} A`] as [string, string])}
                    value={charger.failsafe_current.toString()}
                    placeholder={util.toLocaleFixed(charger.failsafe_current / 1000, 3) + " A"}
                    disabled={charger.failsafe_timeout == 0}
                    onValue={(v) => update({failsafe_current: parseInt(v)})} />
            </FormRow>
        </>];
    }

    render(props: {}, state: API.getType["cm_modbus_tcp/config"] & CMModbusTCPState) {
        if (!util.render_allowed())
            return <SubPage name="cm_modbus_tcp" />;

        // The state reflects the configuration that was active at boot, so use the stored names, not the edited ones.
        const stored_chargers = API.get("cm_modbus_tcp/config").chargers;

        return (
            <SubPage name="cm_modbus_tcp" title={__("cm_modbus_tcp.content.cm_modbus_tcp")}>
                <SubPage.Status collapsed={state.live.chargers.length == 0}>
                    {state.live.chargers.map((charger, i) =>
                        <ChargerStatusCard key={i} name={charger.name || `#${i + 1}`} charger={charger} />
                    )}
                </SubPage.Status>

                <SubPage.Config id="cm_modbus_tcp_config_form" isDirty={this.isDirty()} onSave={this.save} onDirtyChange={this.setDirty}>
                    <FormRow label={__("cm_modbus_tcp.content.chargers")} help={__("cm_modbus_tcp.content.chargers_help")}>
                        <Table nestingDepth={1} // We are not nested, but this also reduces the modal's size to lg
                            columnNames={[__("cm_modbus_tcp.content.name"), __("cm_modbus_tcp.content.table_host"), __("cm_modbus_tcp.content.type")]}
                            rows={state.chargers.map((charger, i) => ({
                                columnValues: [
                                    charger.name,
                                    `${charger.host}:${charger.port}`,
                                    type_name(charger.type),
                                ],
                                editTitle: __("cm_modbus_tcp.content.edit_charger_title"),
                                onEditShow: async () => this.setState({editCharger: {...charger}}),
                                onEditGetChildren: () => this.charger_inputs(state.editCharger, i, val => this.setState({editCharger: {...this.state.editCharger, ...val}})),
                                onEditSubmit: async () => {
                                    this.setState({chargers: state.chargers.map((c, k) => i === k ? this.state.editCharger : c)});
                                    this.setDirty(true);
                                },
                                onRemoveClick: async () => {
                                    this.setState({chargers: state.chargers.filter((_, k) => k != i)});
                                    this.setDirty(true);
                                    return true;
                                },
                            }))}
                            addEnabled={state.chargers.length < MAX_CHARGERS}
                            addTitle={__("cm_modbus_tcp.content.add_charger_title")}
                            addMessage={__("cm_modbus_tcp.content.add_charger_message")(state.chargers.length, MAX_CHARGERS)}
                            onAddShow={async () => this.setState({addCharger: new_charger()})}
                            onAddGetChildren={() => this.charger_inputs(state.addCharger, -1, val => this.setState({addCharger: {...this.state.addCharger, ...val}}))}
                            onAddSubmit={async () => {
                                this.setState({chargers: state.chargers.concat(this.state.addCharger)});
                                this.setDirty(true);
                            }} />
                    </FormRow>
                </SubPage.Config>
            </SubPage>
        );
    }
}

export function pre_init() {
}

export function init() {
}
