import { Badge } from '@databricks/appkit-ui/react';
import { Award } from 'lucide-react';
import { TONE } from '@/lib/tones';

const STATUS_TONE: Record<string, string> = {
  pending: TONE.warning,
  confirmed: TONE.info,
  shipped: TONE.accent,
  delivered: TONE.success,
  cancelled: TONE.danger,
};

export function OrderStatusBadge({ status }: { status: string }) {
  return <Badge className={`${STATUS_TONE[status] ?? TONE.neutral} capitalize`}>{status}</Badge>;
}

const PRIORITY_TONE: Record<string, string> = {
  urgent: TONE.danger,
  high: TONE.warning,
  normal: TONE.info,
  standard: TONE.info,
  low: TONE.neutral,
};

export function PriorityBadge({ priority }: { priority?: string | null }) {
  if (!priority) return null;
  return (
    <Badge className={`${PRIORITY_TONE[priority.toLowerCase()] ?? TONE.neutral} capitalize`}>{priority} priority</Badge>
  );
}

const TIER_TONE: Record<string, string> = {
  bronze: 'bg-orange-100 text-orange-800 dark:bg-orange-500/15 dark:text-orange-300',
  silver: TONE.neutral,
  gold: TONE.warning,
  platinum: TONE.accent,
};

export function LoyaltyTierBadge({ tier }: { tier: string }) {
  return (
    <Badge className={`${TIER_TONE[tier.toLowerCase()] ?? TONE.info} gap-1 capitalize`}>
      <Award className="h-3 w-3" /> {tier}
    </Badge>
  );
}
