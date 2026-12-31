"""Dagster calendar partitions and native launch tags."""

from collections.abc import Sequence

import dagster as dg

from report_workbench.domain.periods import PeriodType, ReportPeriod
from report_workbench.domain.variants import validate_variants

REPORT_PARTITIONS = dg.MonthlyPartitionsDefinition(
    start_date="2026-01-01", end_offset=1
)
PERIOD_PARTITIONS = {
    "monthly": REPORT_PARTITIONS,
    "daily": dg.DailyPartitionsDefinition(start_date="2026-01-01", end_offset=1),
    "quarterly": dg.TimeWindowPartitionsDefinition(
        start="2026-01-01", fmt="%Y-%m-%d", cron_schedule="0 0 1 */3 *", end_offset=1
    ),
    "annual": dg.TimeWindowPartitionsDefinition(
        start="2025-01-01", fmt="%Y-%m-%d", cron_schedule="0 0 1 1 *", end_offset=1
    ),
}


def partitions_for(
    period_type: PeriodType, variants: Sequence[str] = ()
) -> dg.PartitionsDefinition:
    time_partitions = PERIOD_PARTITIONS[period_type]
    if not variants:
        return time_partitions
    keys = validate_variants([v for v in variants if v != "_shared"])
    if "_shared" in variants:
        keys = (*keys, "_shared")
    return dg.MultiPartitionsDefinition(
        {
            "period": time_partitions,
            "variant": dg.StaticPartitionsDefinition(keys),
        }
    )


def native_partition_tags(month: str, variant: str | None = None) -> dict[str, str]:
    period = ReportPeriod.parse(month)
    start = period.start.isoformat()
    if variant is None:
        return {"dagster/partition": start}
    definition = partitions_for(period.period_type, (variant,))
    return dict(
        definition.get_tags_for_partition_key(
            dg.MultiPartitionKey({"period": start, "variant": variant})
        )
    )
