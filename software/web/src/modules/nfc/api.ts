interface AuthorizedTag {
    user_id: number;
    tag_type: number;
    tag_id: string;
}

export interface config {
    authorized_tags: AuthorizedTag[];
    deadtime_post_start: number
}

interface SeenTagAt {
    tag_type: number;
    tag_id: string;
    seen_at: number;
}

export type seen_tags_at = SeenTagAt[];

export interface inject_tag {
    tag_type: number;
    tag_id: string;
}

export type inject_tag_start = inject_tag;

export type inject_tag_stop = inject_tag;
