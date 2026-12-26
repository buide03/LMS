"""Unified offline evaluation runner for LMS suites."""

from __future__ import annotations

import sys
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Annotated

import typer

from evals import phoenix as phoenix_export
from evals.analytics.analytics_eval import format_analytics_report, run_analytics_eval
from evals.content.ocr_eval import format_report, run_ocr_eval
from evals.rag.rag_eval import format_rag_report, run_rag_eval
from evals.tutor.tutor_eval import (
    CaseSelectionError,
    Split,
    TutorExperimentData,
    format_tutor_report,
    missing_credentials,
    run_tutor_eval,
)
from lms.core import llm
from lms.core.config import get_settings


class SuiteName(StrEnum):
    CONTENT = "content"
    RAG = "rag"
    TUTOR = "tutor"
    ANALYTICS = "analytics"
    ALL = "all"


app = typer.Typer(
    add_completion=False,
    help="Chạy bộ đánh giá offline và kiểm tra ngưỡng nghiệm thu.",
)


@app.command()
def run(
    suite: Annotated[
        SuiteName,
        typer.Option(
            "--suite", help="Nhóm eval cần chạy: content|rag|tutor|analytics|all."
        ),
    ] = SuiteName.ALL,
    book: Annotated[
        str | None,
        typer.Option("--book", help="Chỉ định một mã sách cho suite content."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="Thư mục data gốc (mặc định theo cấu hình)."),
    ] = None,
    results_dir: Annotated[
        Path | None,
        typer.Option("--results-dir", help="Thư mục lưu JSON kết quả eval."),
    ] = None,
    live: Annotated[
        bool,
        typer.Option(
            "--live", envvar="TUTOR_EVAL_LIVE", help="Bật gọi LLM thật cho suite Tutor."
        ),
    ] = False,
    tutor_split: Annotated[
        Split,
        typer.Option("--tutor-split", help="Chọn tập ca Tutor: all, dev hoặc test."),
    ] = Split.ALL,
    case_ids: Annotated[
        str | None,
        typer.Option(
            "--case-ids", help="Chỉ chạy các mã ca Tutor, cách nhau bằng dấu phẩy."
        ),
    ] = None,
    repeat: Annotated[
        int | None,
        typer.Option("--repeat", min=1, help="Số lần chạy mỗi ca Tutor (mặc định 1)."),
    ] = None,
    tutor_empty_profile: Annotated[
        bool,
        typer.Option(
            "--tutor-empty-profile", help="Mô phỏng hồ sơ Tutor không có lịch sử."
        ),
    ] = False,
    analytics_live: Annotated[
        bool,
        typer.Option(
            "--analytics-live",
            help="Dùng LLM thật để chấm chất lượng báo cáo Analytics giả lập.",
        ),
    ] = False,
    phoenix: Annotated[
        bool,
        typer.Option(
            "--phoenix/--no-phoenix", help="Đẩy kết quả Tutor và RAG lên Phoenix."
        ),
    ] = False,
) -> None:
    phoenix_settings = get_settings() if phoenix else None
    if phoenix_settings is not None and not phoenix_settings.phoenix_base_url.strip():
        raise typer.BadParameter(
            "Cần đặt PHOENIX_BASE_URL để đẩy kết quả lên Phoenix.",
            param_hint="--phoenix",
        )
    if suite not in {SuiteName.TUTOR, SuiteName.ALL} and (
        case_ids is not None or repeat is not None or tutor_empty_profile
    ):
        raise typer.BadParameter("Dùng các tuỳ chọn này với --suite tutor hoặc all.")
    selected_ids = None
    if case_ids is not None:
        selected_ids = {case_id.strip() for case_id in case_ids.split(",")}
        if "" in selected_ids:
            raise typer.BadParameter(
                "Danh sách có mã ca rỗng.", param_hint="--case-ids"
            )
    targets = (
        [SuiteName.CONTENT, SuiteName.RAG, SuiteName.TUTOR, SuiteName.ANALYTICS]
        if suite == SuiteName.ALL
        else [suite]
    )

    any_failed = False
    for target in targets:
        if phoenix and target not in {SuiteName.RAG, SuiteName.TUTOR}:
            typer.echo(f"Suite '{target}' chưa hỗ trợ đẩy Phoenix.")
        if target == SuiteName.CONTENT:
            resolved_data = (
                data_dir if data_dir is not None else get_settings().lms_data_dir
            )
            report = run_ocr_eval(
                resolved_data,
                book_id=book,
                results_dir=results_dir,
            )
            typer.echo(format_report(report))
            if report.status == "failed":
                any_failed = True
        elif target == SuiteName.RAG:
            query_results = [] if phoenix_settings is not None else None
            rag_report = run_rag_eval(
                results_dir=results_dir, query_results=query_results
            )
            if rag_report is None:
                typer.echo(
                    "Cảnh báo: Không kết nối được PostgreSQL; bỏ qua suite 'rag'."
                )
            else:
                typer.echo(format_rag_report(rag_report))
                if rag_report.answer_leaks:
                    any_failed = True
                if phoenix_settings is not None and query_results:
                    phoenix_export.publish(
                        phoenix_settings,
                        partial(
                            phoenix_export.rag_experiment, query_results, live=live
                        ),
                        emit=typer.echo,
                    )
        elif target == SuiteName.TUTOR:
            if not live:
                typer.echo(
                    "Cảnh báo: Bỏ qua suite 'tutor'. Dùng --live để bật LLM thật."
                )
                continue
            settings = get_settings()
            missing = missing_credentials(settings)
            if missing:
                typer.echo(
                    f"Cảnh báo: Bỏ qua suite 'tutor' vì thiếu {', '.join(missing)}."
                )
                continue
            try:
                experiment_data = (
                    TutorExperimentData() if phoenix_settings is not None else None
                )
                tutor_report = run_tutor_eval(
                    settings=settings,
                    split=tutor_split,
                    case_ids=selected_ids,
                    repeat=repeat,
                    empty_profile=tutor_empty_profile,
                    results_dir=results_dir,
                    emit=typer.echo,
                    experiment_data=experiment_data,
                )
            except CaseSelectionError as exc:
                raise typer.BadParameter(str(exc), param_hint="--case-ids") from exc
            typer.echo(format_tutor_report(tutor_report))
            if tutor_report.status == "failed":
                any_failed = True
            if phoenix_settings is not None and experiment_data is not None:
                phoenix_export.publish(
                    phoenix_settings,
                    partial(
                        phoenix_export.tutor_experiment,
                        settings,
                        experiment_data,
                        tutor_report,
                        live=live,
                        repeat=repeat or 1,
                    ),
                    emit=typer.echo,
                )
        elif target == SuiteName.ANALYTICS:
            try:
                analytics_report = run_analytics_eval(
                    results_dir=results_dir, judge_quality=analytics_live
                )
            except llm.LLMError as exc:
                typer.echo(f"Analytics cần kiểm tra lỗi LLM ({type(exc).__name__}).")
                any_failed = True
                continue
            typer.echo(format_analytics_report(analytics_report))
            if analytics_report.status == "failed":
                any_failed = True

    if any_failed:
        raise typer.Exit(1)


def main() -> None:
    """Emit UTF-8 output on Windows consoles and run the eval CLI."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    app()


if __name__ == "__main__":
    main()
