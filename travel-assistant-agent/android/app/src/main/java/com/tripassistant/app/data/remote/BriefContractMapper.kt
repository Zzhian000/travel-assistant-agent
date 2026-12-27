package com.tripassistant.app.data.remote

import com.tripassistant.app.domain.model.TravelBrief

/**
 * Maps the Android brief to the frozen v1 request shape.
 *
 * Arrival/departure statements are constraints, not plan item IDs. Only explicit
 * place/day/date locks are sent in locked_items with a reference that can match the plan.
 */
object BriefContractMapper {
    fun toDto(brief: TravelBrief): TripBriefInputDto {
        val budgetAmountMinor = brief.budgetTotal.trim().toLongOrNull()?.times(100)
        val transportModes = when {
            "公共交通" in brief.transport -> listOf("public_transit", "walking")
            "自驾" in brief.transport -> listOf("driving")
            else -> listOf("walking")
        }
        return TripBriefInputDto(
            origin = brief.origin.takeIf { it.isNotBlank() },
            destinations = brief.destination.takeIf { it.isNotBlank() }?.let {
                listOf(DestinationInputDto(name = it))
            },
            start_date = brief.startDate.takeIf { it.isNotBlank() },
            end_date = brief.endDate.takeIf { it.isNotBlank() },
            traveler_count = brief.travelers,
            traveler_profile = brief.companions.mapIndexed { index, label ->
                TravelerProfileDto(role = "companion_${index + 1}", preferences = listOf(label))
            },
            budget = budgetAmountMinor?.let {
                BudgetInputDto(amount_minor = it, currency = brief.currency, basis = "total")
            },
            preferences = brief.preferences,
            pace = when {
                "慢" in brief.pace || "松" in brief.pace -> "relaxed"
                "紧凑" in brief.pace -> "intensive"
                else -> "moderate"
            },
            transport_modes = transportModes,
            accommodation = brief.accommodation.takeIf { it.isNotBlank() },
            must_visit = brief.mustVisit.map { PlaceInputDto(name = it) },
            avoid = brief.avoid,
            locked_items = brief.lockedItems.mapNotNull(::mapExplicitLock),
            arrival_constraint = brief.arrivalConstraint.takeIf { it.isNotBlank() },
            departure_constraint = brief.departureConstraint.takeIf { it.isNotBlank() },
            accessibility = brief.preferences.filter { "无障碍" in it || "少台阶" in it },
            dietary = brief.preferences.filter { "不吃" in it || "素食" in it },
        )
    }

    private fun mapExplicitLock(raw: String): LockedItemInputDto? {
        val value = raw.trim()
        if (value.isBlank()) return null
        val day = Regex("""第\s*([1-9]\d?)\s*天""").find(value)
        if (day != null) {
            return LockedItemInputDto(
                target_kind = "day",
                target_ref = "day_${day.groupValues[1]}",
                reason = value,
            )
        }
        val date = Regex("""\b(20\d{2}-\d{2}-\d{2})\b""").find(value)?.groupValues?.getOrNull(1)
        if (date != null) {
            return LockedItemInputDto(
                target_kind = "date",
                target_ref = date,
                reason = value,
            )
        }
        // A free-form lock is sent as a real place name, never as a synthetic locked_N item ID.
        val place = value
            .substringBefore(" @")
            .substringBefore("（")
            .substringBefore("(")
            .trim()
        if (place.isBlank() || Regex("""^(?:抵达|返程|到达|离开)$""").matches(place)) return null
        return LockedItemInputDto(
            target_kind = "place",
            target_ref = place,
            reason = value,
        )
    }
}
