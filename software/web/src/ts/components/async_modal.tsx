/* esp32-firmware
 * Copyright (C) 2022 Erik Fleckstein <erik@tinkerforge.com>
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

import { h, Component, render, ComponentChildren } from "preact";
import { Button, Modal } from "react-bootstrap";
import * as util from "../../ts/util";

interface AsyncModalProps {
}

interface AsyncModalParams {
    title: () => string;
    body: () => ComponentChildren;
    no_variant: string;
    no_text: () => string;

    yes_variant: string;
    yes_text: () => string;
    yes_delay_s?: number;

    nestingDepth?: number
    size?: "sm" | "lg" | "xl";
}

interface AsyncModalState extends AsyncModalParams {
    show: boolean;
    yes_remaining: number;

    promiseResolve: (value: boolean | PromiseLike<boolean>) => void;
}

export class AsyncModal extends Component<AsyncModalProps, AsyncModalState> {
    constructor() {
        super();

        this.params = {
            title: () => "",
            body: () => "",
            no_variant: "secondary",
            no_text: () => "",
            yes_variant: "primary",
            yes_text: () => "",
        };
    }
    params: AsyncModalParams;
    private yes_timer: number;

    override componentWillUnmount() {
        window.clearInterval(this.yes_timer);
    }

    show = async (strings: AsyncModalParams) => {
        return new Promise<boolean>((resolve) => {
            window.clearInterval(this.yes_timer);
            const delay = strings.yes_delay_s ?? 0;
            this.params = strings;
            this.setState({
                show: true,
                yes_remaining: delay,
                promiseResolve: resolve,
                ...strings,
            });
            if (delay > 0) {
                const deadline = performance.now() + delay * 1000;
                this.yes_timer = window.setInterval(() => {
                    const remaining = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
                    this.setState({yes_remaining: remaining});
                    if (remaining === 0)
                        window.clearInterval(this.yes_timer);
                }, 1000);
            }
        });
    };

    hide = (b: boolean) => {
        if (b && this.state.yes_remaining > 0)
            return;

        window.clearInterval(this.yes_timer);
        this.state.promiseResolve(b);
        this.setState({
            show: false,
            promiseResolve: null,
        });
    };

    render(props: AsyncModalProps, state: Readonly<AsyncModalState>) {
        const body = this.params.body();
        return (
           <Modal show={state.show}
                    onHide={() => {this.hide(false)}}
                    centered
                    backdropClassName={this.state.nestingDepth ? "modal-backdrop-" + this.state.nestingDepth : ""}
                    className={this.state.nestingDepth ? "modal-" + this.state.nestingDepth : ""}
                    size={this.state.size ?? "xl"}>
                {/* There seems to be an incompatibility between preact's and react-bootstrap's typings*/ }
                <Modal.Header {...{closeButton: true} as any}>
                    <span class="modal-title form-label">{this.params.title()}</span>
                </Modal.Header>
                <Modal.Body className={typeof body === "string" ? "message-box-body" : ""}>{body}</Modal.Body>
                <Modal.Footer>
                    {state.no_variant ?
                    <Button variant={state.no_variant} onClick={() => {this.hide(false)}}>
                        {this.params.no_text()}
                    </Button> : undefined}
                    <Button variant={state.yes_variant} disabled={state.yes_remaining > 0} onClick={() => {this.hide(true)}}>
                        {this.params.yes_text()}{state.yes_remaining > 0 ? ` (${state.yes_remaining} s)` : ""}
                    </Button>
                </Modal.Footer>
            </Modal>
        );
    }
}

export function init_async_modal() {
    render(<AsyncModal ref={util.async_modal_ref}/>, document.getElementById('async_modal'))
}
