#pragma once
#include <cstdint>
#include <vector>
#include <string>
#include <stdexcept>
struct GridDesc { int nx,ny,nz; uint64_t stride_y,stride_z; int halo; };
struct Region { int x0,x1,y0,y1,z0,z1; };
struct Term { int x,y,z; double w; };
inline int radius(const std::string& op){if(op!="S7")throw std::invalid_argument("S7 only");return 1;}
inline std::vector<Term> terms(const std::string& op){radius(op);return {{0,0,0,.4},{-1,0,0,.1},{1,0,0,.1},{0,-1,0,.1},{0,1,0,.1},{0,0,-1,.1},{0,0,1,.1}};}
