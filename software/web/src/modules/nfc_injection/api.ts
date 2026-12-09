//APIPath:nfc/
export interface inject_tag {
    tag_type: number;
    tag_id: string;
}

export type inject_tag_start = inject_tag;

export type inject_tag_stop = inject_tag;
