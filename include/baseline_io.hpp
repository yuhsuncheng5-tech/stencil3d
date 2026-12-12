#pragma once
#include <vector>
#include <string>
#include <fstream>
#include <stdexcept>
#include <limits>
#include <iostream>
struct Problem {
 int nx,ny,nz,steps; size_t n; std::vector<float> input; std::string output;
 Problem(int argc,char** argv) {
  if(argc!=9 || std::string(argv[1])!="S7" || std::string(argv[8])!="fp32") throw std::runtime_error("usage: solver S7 NX NY NZ STEPS INPUT OUTPUT fp32");
  nx=std::stoi(argv[2]); ny=std::stoi(argv[3]); nz=std::stoi(argv[4]); steps=std::stoi(argv[5]);
  if(nx<3||ny<3||nz<3||steps<0) throw std::runtime_error("invalid dimensions or steps");
  n=1; for(int d:{nx,ny,nz}) { if(n>std::numeric_limits<size_t>::max()/sizeof(float)/size_t(d)) throw std::runtime_error("grid too large"); n*=d; }
  input.resize(n); std::ifstream f(argv[6],std::ios::binary); if(!f.read(reinterpret_cast<char*>(input.data()),n*sizeof(float))||f.peek()!=EOF) throw std::runtime_error("invalid input size"); output=argv[7];
 }
 void save(const std::vector<float>& a) const { std::ofstream f(output,std::ios::binary); if(!f.write(reinterpret_cast<const char*>(a.data()),n*sizeof(float))) throw std::runtime_error("output write failed"); }
};
