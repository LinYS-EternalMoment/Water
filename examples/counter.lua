function counter(n)
  local c = 0
  for i = 1, n do
    c = c + i
  end
  return c
end
print(counter(6))
