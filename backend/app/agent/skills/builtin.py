from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from backend.app.agent.schemas import (
    EvaluateEligibilityArguments,
    GetMyOrderArguments,
    SearchAfterSalesPolicyArguments,
    SearchProductsArguments,
)
from backend.app.agent.skills.base import (
    SkillContext,
    SkillDefinition,
    SkillRiskLevel,
)
from backend.app.agent.skills.registry import SkillRegistry
from backend.app.core.exceptions import AppError
from backend.app.models import KnowledgeCategory
from backend.app.services.after_sales_eligibility import AfterSalesEligibilityService
from backend.app.services.orders import OrderService
from backend.app.services.products import ProductService


def _get_my_order(context: SkillContext, raw_arguments: BaseModel) -> dict[str, Any]:
    if not isinstance(raw_arguments, GetMyOrderArguments):
        raise TypeError("Unexpected arguments model")
    order = OrderService(context.session).get_order_for_user_by_no(
        order_no=raw_arguments.order_no,
        user_id=context.user_id,
    )
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "status": order.status,
        "product_id": order.product.id,
        "product_name": order.product.name,
        "carrier": order.carrier,
        "tracking_no": order.tracking_no,
        "logistics_status": order.logistics_status,
        "logistics_updated_at": (
            order.logistics_updated_at.isoformat()
            if order.logistics_updated_at is not None
            else None
        ),
    }


def _search_products(context: SkillContext, raw_arguments: BaseModel) -> dict[str, Any]:
    if not isinstance(raw_arguments, SearchProductsArguments):
        raise TypeError("Unexpected arguments model")
    products = ProductService(context.session).search(
        query=raw_arguments.query,
        limit=raw_arguments.limit,
    )
    return {
        "products": [
            {
                "id": product.id,
                "name": product.name,
                "description": product.description,
                "specs": product.specs_json,
                "price": str(product.price),
                "stock_quantity": product.stock_quantity,
            }
            for product in products
        ]
    }


def _search_policy(context: SkillContext, raw_arguments: BaseModel) -> dict[str, Any]:
    if not isinstance(raw_arguments, SearchAfterSalesPolicyArguments):
        raise TypeError("Unexpected arguments model")
    if context.rag_service is None:
        raise AppError(
            status_code=503,
            code="rag_service_unavailable",
            message="售后政策检索服务不可用",
        )
    rag_context = context.rag_service.retrieve_sync(
        question=raw_arguments.query,
        product_id=raw_arguments.product_id,
        categories=(
            KnowledgeCategory.BUSINESS_POLICY,
            KnowledgeCategory.SUPPORT_SOP,
            KnowledgeCategory.PRODUCT,
        ),
    )
    return {
        "grounded": rag_context.grounded,
        "evidence": rag_context.evidence,
        "citations": [citation.model_dump(mode="json") for citation in rag_context.citations],
    }


def _evaluate_eligibility(
    context: SkillContext,
    raw_arguments: BaseModel,
) -> dict[str, Any]:
    if not isinstance(raw_arguments, EvaluateEligibilityArguments):
        raise TypeError("Unexpected arguments model")
    order = OrderService(context.session).get_order_for_user_by_no(
        order_no=raw_arguments.order_no,
        user_id=context.user_id,
    )
    eligibility = AfterSalesEligibilityService().evaluate(
        order=order,
        request_type=raw_arguments.request_type,
        issue_description=raw_arguments.issue_description,
    )
    return eligibility.to_response().model_dump(mode="json")


def build_default_skill_registry() -> SkillRegistry:
    registry = SkillRegistry()
    registry.register(
        SkillDefinition(
            name="order_lookup",
            legacy_name="get_my_order",
            display_name="本人订单查询",
            version="v1",
            description="查询当前登录消费者本人的订单、物流和商品归属。",
            when_to_use="用户提供订单号并要求查询订单、物流或售后事实时使用。",
            arguments_model=GetMyOrderArguments,
            handler=_get_my_order,
            risk_level=SkillRiskLevel.READ_ONLY,
        )
    )
    registry.register(
        SkillDefinition(
            name="product_lookup",
            legacy_name="search_products",
            display_name="商品事实查询",
            version="v1",
            description="查询商品参数、实时价格、库存和上下架状态。",
            when_to_use="用户咨询商品功能、参数、价格、库存或商品比较时使用。",
            arguments_model=SearchProductsArguments,
            handler=_search_products,
            risk_level=SkillRiskLevel.READ_ONLY,
        )
    )
    registry.register(
        SkillDefinition(
            name="policy_grounding",
            legacy_name="search_after_sales_policy",
            display_name="政策证据检索",
            version="v1",
            description="检索带来源引用的商品说明、售后政策与客服 SOP。",
            when_to_use="回答制度、期限、流程或故障排查问题时使用。",
            arguments_model=SearchAfterSalesPolicyArguments,
            handler=_search_policy,
            risk_level=SkillRiskLevel.READ_ONLY,
        )
    )
    registry.register(
        SkillDefinition(
            name="after_sales_eligibility",
            display_name="售后资格校验",
            version="v1",
            description="由确定性规则计算售后期限、质保和可退余额。",
            when_to_use="仅在订单事实和政策证据已取得后，由后端业务节点调用。",
            arguments_model=EvaluateEligibilityArguments,
            handler=_evaluate_eligibility,
            risk_level=SkillRiskLevel.BACKEND_ONLY,
            exposed_to_model=False,
        )
    )
    return registry
