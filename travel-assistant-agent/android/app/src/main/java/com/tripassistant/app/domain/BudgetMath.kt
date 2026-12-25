package com.tripassistant.app.domain

import com.tripassistant.app.domain.model.BudgetCategory
import com.tripassistant.app.domain.model.BudgetCertainty
import com.tripassistant.app.domain.model.BudgetSummary

object BudgetMath {
    val categoryDefinitions = listOf(
        Triple("transport", "往返交通", "大交通与城际接驳"),
        Triple("stay", "住宿", "按晚数估算"),
        Triple("food", "餐饮", "正餐与咖啡小吃"),
        Triple("tickets", "门票与体验", "需预约项目单独提示"),
        Triple("local", "市内交通", "地铁、公交与打车"),
        Triple("shopping", "购物与机动", "不含大额购物"),
        Triple("buffer", "应急预留", "不可预见支出"),
    )

    fun summary(
        amounts: Map<String, Double?>,
        limit: Double?,
        currency: String = "CNY",
        notes: Map<String, String> = emptyMap(),
    ): BudgetSummary {
        val categories = categoryDefinitions.map { (id, label, defaultNote) ->
            val amount = amounts[id]
            BudgetCategory(
                id = id,
                label = label,
                amount = amount,
                certainty = when {
                    amount == null -> BudgetCertainty.UNKNOWN
                    id == "transport" || id == "stay" -> BudgetCertainty.ESTIMATED
                    else -> BudgetCertainty.CONFIRMED
                },
                note = notes[id] ?: if (amount == null) "待核实，不计入已知合计" else defaultNote,
            )
        }
        return BudgetSummary(currency = currency, limit = limit, categories = categories)
    }

    fun withLimit(summary: BudgetSummary, newLimit: Double): BudgetSummary =
        summary.copy(limit = newLimit)

    fun formatMoney(amount: Double?, currency: String = "CNY"): String {
        if (amount == null) return "待核实"
        val symbol = if (currency == "CNY") "¥" else "$currency "
        return if (amount % 1.0 == 0.0) "$symbol${amount.toLong()}" else "$symbol%.1f".format(amount)
    }
}
