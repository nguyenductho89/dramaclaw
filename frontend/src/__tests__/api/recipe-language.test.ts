import { afterEach, describe, expect, it } from "vitest";

import { recipeLanguageField, setRecipeProjectLanguage } from "@/api/recipe-language";

describe("recipe request language", () => {
  afterEach(() => setRecipeProjectLanguage(undefined));

  it("sends nothing until an English project is open", () => {
    expect(recipeLanguageField()).toEqual({});
    setRecipeProjectLanguage("zh");
    expect(recipeLanguageField()).toEqual({});
  });

  it("asks for the English recipes for an English project and stops when it closes", () => {
    setRecipeProjectLanguage("en");
    expect(recipeLanguageField()).toEqual({ language: "en" });
    setRecipeProjectLanguage(undefined);
    expect(recipeLanguageField()).toEqual({});
  });
});
