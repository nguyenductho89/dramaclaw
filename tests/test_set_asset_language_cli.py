import json

from typer.testing import CliRunner

from novelvideo.cli import app


def test_changing_the_language_forgets_stored_analysis_results(tmp_path):
    """Chunk results written in the old language must not be replayed into the new one."""
    import asyncio

    from novelvideo.sqlite_store import SQLiteStore

    async def seed():
        store = SQLiteStore("u/p", output_dir=str(tmp_path), state_dir=str(tmp_path))
        await store._ensure_db()
        db = await store._ensure_db()
        await db.execute(
            "INSERT INTO story_analysis_item_cache (artifact_type, cache_key, result_json) "
            "VALUES ('scene_environment', 'k', '{}')"
        )
        await db.commit()
        await store.close()

    async def count():
        store = SQLiteStore("u/p", output_dir=str(tmp_path), state_dir=str(tmp_path))
        db = await store._ensure_db()
        async with db.execute("SELECT COUNT(*) FROM story_analysis_item_cache") as cur:
            row = await cur.fetchone()
        await store.close()
        return row[0]

    (tmp_path / "project_config.json").write_text(json.dumps({"asset_language": "zh"}))
    asyncio.run(seed())
    assert asyncio.run(count()) == 1

    result = CliRunner().invoke(app, ["set-asset-language", "en", "--state-dir", str(tmp_path)])

    assert result.exit_code == 0, result.output
    assert json.loads((tmp_path / "project_config.json").read_text())["asset_language"] == "en"
    assert asyncio.run(count()) == 0
