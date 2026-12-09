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
