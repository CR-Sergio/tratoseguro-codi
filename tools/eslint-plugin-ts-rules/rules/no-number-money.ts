import { AST_NODE_TYPES, ESLintUtils, type TSESTree } from "@typescript-eslint/utils";
import { isMoneyName } from "./money-names.ts";

type Node = TSESTree.Node;

export const MESSAGE =
  "Money is Mxn (bigint centavos). Parse at the edge with mxn.parseDecimal(); use mxn.add/sub/applyBps/allocate.";

const ROUNDING = new Set(["round", "floor", "ceil", "trunc"]);
const NUMBER_PARSERS = new Set(["Number", "parseFloat", "parseInt"]);
const ARITH = new Set(["+", "-", "*", "/", "%"]);

function keyName(key: Node): string | undefined {
  if (key.type === AST_NODE_TYPES.Identifier) return key.name;
  if (key.type === AST_NODE_TYPES.Literal && typeof key.value === "string") return key.value;
  return undefined;
}

function isNumericLiteral(node: Node): boolean {
  if (node.type === AST_NODE_TYPES.Literal) return typeof node.value === "number";
  return node.type === AST_NODE_TYPES.UnaryExpression && node.operator === "-" && isNumericLiteral(node.argument);
}

function isNumberType(t: TSESTree.TypeNode): boolean {
  switch (t.type) {
    case AST_NODE_TYPES.TSNumberKeyword:
      return true;
    case AST_NODE_TYPES.TSLiteralType:
      return t.literal.type === AST_NODE_TYPES.Literal ? typeof t.literal.value === "number" : t.literal.type === AST_NODE_TYPES.UnaryExpression;
    case AST_NODE_TYPES.TSUnionType: {
      const rest = t.types.filter((m) => m.type !== AST_NODE_TYPES.TSNullKeyword && m.type !== AST_NODE_TYPES.TSUndefinedKeyword);
      return rest.length > 0 && rest.every(isNumberType);
    }
    case AST_NODE_TYPES.TSArrayType:
      return isNumberType(t.elementType);
    case AST_NODE_TYPES.TSTypeOperator:
      return t.typeAnnotation !== undefined && isNumberType(t.typeAnnotation);
    case AST_NODE_TYPES.TSTypeReference: {
      const arg = t.typeArguments?.params[0];
      return t.typeName.type === AST_NODE_TYPES.Identifier && ["Array", "ReadonlyArray"].includes(t.typeName.name) && arg !== undefined && isNumberType(arg);
    }
    default:
      return false;
  }
}

function annotationIsNumber(a: TSESTree.TSTypeAnnotation | undefined): boolean {
  return a !== undefined && isNumberType(a.typeAnnotation);
}

function isMoneyExpr(node: Node): boolean {
  if (node.type === AST_NODE_TYPES.Identifier) return isMoneyName(node.name);
  if (node.type === AST_NODE_TYPES.MemberExpression && !node.computed) return isMoneyExpr(node.property);
  return false;
}

function isNumberish(node: Node): boolean {
  if (isNumericLiteral(node)) return true;
  if (node.type === AST_NODE_TYPES.CallExpression) {
    const c = node.callee;
    if (c.type === AST_NODE_TYPES.Identifier) return NUMBER_PARSERS.has(c.name);
    return c.type === AST_NODE_TYPES.MemberExpression && c.object.type === AST_NODE_TYPES.Identifier && c.object.name === "Math" && c.property.type === AST_NODE_TYPES.Identifier && ROUNDING.has(c.property.name);
  }
  if (node.type === AST_NODE_TYPES.BinaryExpression && ARITH.has(node.operator)) {
    return isNumericLiteral(node.left) || isNumericLiteral(node.right);
  }
  return false;
}

function startsWithZodNumber(node: Node): boolean {
  let cur: Node = node;
  while (cur.type === AST_NODE_TYPES.CallExpression && cur.callee.type === AST_NODE_TYPES.MemberExpression) {
    const callee: TSESTree.MemberExpression = cur.callee;
    if (callee.object.type === AST_NODE_TYPES.Identifier && callee.object.name === "z") {
      return callee.property.type === AST_NODE_TYPES.Identifier && callee.property.name === "number";
    }
    cur = callee.object;
  }
  return false;
}

function functionName(fn: Node): Node | undefined {
  if (fn.type === AST_NODE_TYPES.FunctionDeclaration && fn.id) return fn.id;
  const p = fn.parent;
  if (p?.type === AST_NODE_TYPES.VariableDeclarator) return p.id;
  if (p?.type === AST_NODE_TYPES.MethodDefinition || p?.type === AST_NODE_TYPES.Property) return p.key;
  return undefined;
}

export const noNumberMoney = ESLintUtils.RuleCreator.withoutDocs({
  meta: {
    type: "problem",
    messages: { numberMoney: MESSAGE },
    schema: [],
    defaultOptions: [],
  },
  create(context) {
    const reported = new WeakSet<Node>();
    const report = (node: Node): void => {
      if (reported.has(node)) return;
      reported.add(node);
      context.report({ node, messageId: "numberMoney" });
    };
    const moneyKey = (key: Node): boolean => {
      const name = keyName(key);
      return name !== undefined && isMoneyName(name);
    };
    const checkFn = (fn: TSESTree.FunctionLike): void => {
      const name = functionName(fn);
      if (name !== undefined && moneyKey(name) && annotationIsNumber(fn.returnType)) report(fn.returnType ?? fn);
    };

    return {
      Identifier(node) {
        if (isMoneyName(node.name) && annotationIsNumber(node.typeAnnotation)) report(node);
      },
      TSPropertySignature(node) {
        if (moneyKey(node.key) && annotationIsNumber(node.typeAnnotation)) report(node.key);
      },
      PropertyDefinition(node) {
        if (!moneyKey(node.key)) return;
        if (annotationIsNumber(node.typeAnnotation) || (node.value !== null && isNumberish(node.value))) report(node.key);
      },
      TSTypeAliasDeclaration(node) {
        if (isMoneyName(node.id.name) && isNumberType(node.typeAnnotation)) report(node.id);
      },
      FunctionDeclaration: checkFn,
      FunctionExpression: checkFn,
      ArrowFunctionExpression: checkFn,
      VariableDeclarator(node) {
        if (node.id.type === AST_NODE_TYPES.Identifier && isMoneyName(node.id.name) && node.init !== null && isNumberish(node.init)) report(node.id);
      },
      AssignmentExpression(node) {
        if (isMoneyExpr(node.left) && isNumberish(node.right)) report(node.left);
      },
      Property(node) {
        if (!moneyKey(node.key)) return;
        if (isNumberish(node.value) || startsWithZodNumber(node.value)) report(node.key);
      },
      BinaryExpression(node) {
        if (node.operator !== "*" && node.operator !== "/") return;
        const pairs: [Node, Node][] = [[node.left, node.right], [node.right, node.left]];
        for (const [money, other] of pairs) {
          if (isMoneyExpr(money) && other.type === AST_NODE_TYPES.Literal && typeof other.value === "number" && !Number.isInteger(other.value)) report(node);
        }
      },
      CallExpression(node) {
        const c = node.callee;
        const arg = node.arguments[0];
        if (c.type === AST_NODE_TYPES.Identifier && NUMBER_PARSERS.has(c.name) && arg !== undefined && isMoneyExpr(arg)) report(node);
        if (c.type === AST_NODE_TYPES.MemberExpression && c.property.type === AST_NODE_TYPES.Identifier && c.property.name === "toFixed" && isMoneyExpr(c.object)) report(node);
      },
    };
  },
});
