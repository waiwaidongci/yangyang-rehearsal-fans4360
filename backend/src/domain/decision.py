"""Handoff criterion for 排练房送风时段预测."""


RULE = {"metric": 'holdout_mae', "operator": '<=', "threshold": 55,
        "success_action": 'prepare_rehearsal_ventilation', "fallback_action": 'review_booking_outliers'}


def handoff(result):
    value = result["metrics"][RULE["metric"]]
    eligible = value <= RULE["threshold"]
    return {
        **RULE, "observed": value, "eligible": eligible,
        "action": RULE["success_action"] if eligible else RULE["fallback_action"],
        "review_ids": [row["id"] for row in result["records"] if row["review"]],
    }
